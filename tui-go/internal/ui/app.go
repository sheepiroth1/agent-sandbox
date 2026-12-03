package ui

import (
	"fmt"
	"os/exec"
	"strings"
	"time"

	"github.com/charmbracelet/bubbletea"
	"github.com/charmbracelet/lipgloss"

	"agent-sandbox-tui/internal/admin"
	"agent-sandbox-tui/internal/clipboard"
	"agent-sandbox-tui/internal/paths"
	"agent-sandbox-tui/internal/sandbox"
	"agent-sandbox-tui/internal/state"
)

// ---- focus / tabs ----

type focusLevel int

const (
	focusTopTabs focusLevel = iota
	focusSandboxList
	focusRightTabs
	focusTable
)

type topTab int

const (
	tabSandboxes topTab = iota
	tabGlobal
	tabBuild
)

type rightTab int

const (
	rtNetlog rightTab = iota
	rtRules
	rtMounts
)

var topTabNames = []string{"Sandboxes", "Network Rules (Global)", "Build & Images"}
var rightTabNames = []string{"Network Log", "Network Rules", "Mounts"}

// ---- messages ----

type statusTickMsg time.Time
type gatewayResultMsg struct{ status string }
type rowsMsg struct{ rows []sandbox.Row }
type reloadRowsMsg struct{}
type actionResultMsg struct{ text string; severity string }
type buildLogLineMsg struct{ line string }
type buildLogDoneMsg struct{ ok bool }
type createDoneMsg struct{ prof state.Profile }

// Model is the root Bubble Tea model.
type Model struct {
	env    paths.Env
	hasEnv bool
	width  int
	height int

	topTab   topTab
	rightTab rightTab
	focus    focusLevel

	sandbox *sandboxScreen
	rules   *rulesScreen
	global  *globalScreen
	build   *buildScreen
	mounts  *mountsScreen

	gateway     string

	overlays []overlay
	notify   string
	notifyAt time.Time

	quitting bool
	exitCode int
}

// NewModel constructs the root model.
func NewModel() *Model {
	m := &Model{focus: focusSandboxList, gateway: "?"}
	if env, err := paths.LoadEnv(); err == nil {
		m.env = env
		m.hasEnv = true
	}
	m.sandbox = newSandboxScreen(m)
	m.rules = newRulesScreen(m)
	m.global = newGlobalScreen(m)
	m.build = newBuildScreen(m)
	m.mounts = newMountsScreen(m)
	return m
}

// Init starts the async status poll + gateway refresh.
func (m *Model) Init() tea.Cmd {
	return tea.Batch(loadStatusCmd(), loadGatewayCmd())
}

func loadStatusCmd() tea.Cmd {
	return func() tea.Msg { return rowsMsg{rows: sandbox.ListRowsFast()} }
}

func loadGatewayCmd() tea.Cmd {
	return func() tea.Msg {
		out, err := exec.Command("podman", "inspect", "egress-gateway", "--format", "{{.State.Status}}").Output()
		if err != nil || strings.TrimSpace(string(out)) == "" {
			return gatewayResultMsg{status: "stopped"}
		}
		return gatewayResultMsg{status: strings.TrimSpace(string(out))}
	}
}

func tickAgain() tea.Cmd {
	return tea.Tick(2*time.Second, func(t time.Time) tea.Msg { return statusTickMsg(t) })
}

// ---- Update ----

func (m *Model) Update(msg tea.Msg) (tea.Model, tea.Cmd) {
	switch msg := msg.(type) {
	case tea.WindowSizeMsg:
		m.width, m.height = msg.Width, msg.Height
		m.layoutTables()
		return m, nil
	case statusTickMsg:
		cmds := []tea.Cmd{tickAgain()}
		if len(m.overlays) == 0 {
			cmds = append(cmds, loadStatusCmd())
		}
		return m, tea.Batch(cmds...)
	case rowsMsg:
		m.sandbox.setRows(msg.rows)
		m.syncRightPanes()
		return m, nil
	case reloadRowsMsg:
		return m, loadStatusCmd()
	case gatewayResultMsg:
		m.gateway = msg.status
		return m, nil
	case actionResultMsg:
		m.notify = msg.text
		m.notifyAt = time.Now()
		return m, nil
	case buildLogLineMsg:
		if o, ok := m.topOverlay().(*buildLogOverlay); ok {
			o.lines = append(o.lines, msg.line)
			o.viewport.SetContent(strings.Join(o.lines, "\n"))
			return m, o.nextCmd()
		}
		return m, nil
	case buildLogDoneMsg:
		if o, ok := m.topOverlay().(*buildLogOverlay); ok {
			o.done = true
			o.ok = msg.ok
			m.build.refresh(m)
		}
		return m, nil
	case createDoneMsg:
		m.exitCode = 42
		m.quitting = true
		return m, tea.Quit
	case tea.MouseMsg:
		if len(m.overlays) > 0 {
			return m, m.updateOverlay(msg)
		}
		return m, m.handleMouse(msg)
	}

	if len(m.overlays) > 0 {
		return m, m.updateOverlay(msg)
	}

	if k, ok := msg.(tea.KeyMsg); ok {
		if ch := k.String(); m.focus != focusTopTabs {
			switch ch {
			case "/":
				m.pushOverlay(newInputOverlay("search", "filter", func(s string) tea.Cmd {
					m.handleSearch(s)
					return nil
				}))
				return m, m.focusOverlayInput()
			case ":":
				m.pushOverlay(newInputOverlay("command", m.cmdHint(), func(s string) tea.Cmd {
					return m.runAdmin(s)
				}))
				return m, m.focusOverlayInput()
			case "?":
				m.pushOverlay(&helpOverlay{})
				return m, nil
			}
		}
	}
	return m, m.handleKey(msg)
}

func (m *Model) handleMouse(msg tea.MouseMsg) tea.Cmd {
	// Header click → sort. Each table records its header's screen origin +
	// column x-ranges during Render, so a click maps directly to a column.
	if key := m.activeTable().ClickSort(msg.X, msg.Y); key != "" {
		return m.sortBy(key)
	}
	return nil
}

func (m *Model) sortBy(key string) tea.Cmd {
	switch m.topTab {
	case tabSandboxes:
		if m.rightTab == rtRules {
			m.rules.sortBy(key)
			m.rules.render(m)
		}
	case tabGlobal:
		m.global.sortBy(key)
		m.global.render(m)
	case tabBuild:
		// not sortable
	}
	return nil
}

func (m *Model) handleKey(msg tea.Msg) tea.Cmd {
	k, ok := msg.(tea.KeyMsg)
	if !ok {
		return nil
	}
	key := k.String()
	if key == "esc" || key == "escape" {
		m.actionBack()
		return nil
	}
	if key == "ctrl+c" {
		m.quitting = true
		return tea.Quit
	}
	switch m.focus {
	case focusTopTabs:
		switch key {
		case "left":
			if m.topTab > 0 {
				m.topTab--
			}
		case "right":
			if m.topTab < tabBuild {
				m.topTab++
			}
		case "down", "enter":
			m.focusDownIntoTab()
		}
		return nil
	case focusSandboxList:
		return m.sandboxKeys(k)
	case focusRightTabs:
		switch key {
		case "left":
			if m.rightTab > rtNetlog {
				m.rightTab--
			} else {
				m.sandboxFocus()
			}
		case "right":
			if m.rightTab < rtMounts {
				m.rightTab++
			}
		case "down", "enter":
			m.focus = focusTable
			m.activeTable().ensureCursor()
		case "up":
			m.focus = focusTopTabs
		}
		return nil
	case focusTable:
		return m.tableKeys(k)
	}
	return nil
}

func (m *Model) focusDownIntoTab() {
	switch m.topTab {
	case tabSandboxes:
		m.focus = focusSandboxList
	case tabGlobal, tabBuild:
		m.focus = focusTable
		m.activeTable().ensureCursor()
	}
}

func (m *Model) actionBack() {
	switch m.focus {
	case focusTable:
		if m.topTab == tabSandboxes {
			m.focus = focusRightTabs
		} else {
			m.focus = focusTopTabs
		}
	case focusSandboxList, focusRightTabs:
		m.focus = focusTopTabs
	}
}

func (m *Model) tableKeys(k tea.KeyMsg) tea.Cmd {
	key := k.String()
	viewH := m.tableViewHeight()
	t := m.activeTable()
	switch key {
	case "up":
		if t.atTop() {
			m.edgeUp()
			return nil
		}
		t.Move(-1, viewH)
	case "down":
		if t.atBottom() {
			return nil
		}
		t.Move(1, viewH)
	case "left":
		m.edgeLeft()
		return nil
	case "right":
		m.edgeRight()
		return nil
	case "pageup":
		t.Page(-1, viewH)
	case "pagedown":
		t.Page(1, viewH)
	case "home":
		t.Scroll = 0
		t.Cursor = 0
	case "end":
		if len(t.Rows) > 0 {
			t.Cursor = len(t.Rows) - 1
			t.ensureVisible(viewH)
		}
	default:
		return m.tableAction(key)
	}
	return nil
}

func (m *Model) edgeUp() {
	if m.topTab == tabSandboxes {
		m.focus = focusRightTabs
	} else {
		m.focus = focusTopTabs
	}
}
func (m *Model) edgeLeft() { m.edgeUp() }
func (m *Model) edgeRight() { m.edgeUp() }

func (m *Model) sandboxFocus() {
	m.focus = focusSandboxList
	m.sandbox.table.ensureCursor()
}

func (m *Model) activeTable() *Table {
	switch m.topTab {
	case tabSandboxes:
		if m.rightTab == rtRules {
			return m.rules.table
		}
		if m.rightTab == rtMounts {
			return m.mounts.table
		}
		return m.sandbox.table
	case tabGlobal:
		return m.global.table
	case tabBuild:
		return m.build.table
	}
	return m.sandbox.table
}

func (m *Model) layoutTables() {
	if m.width == 0 {
		return
	}
	leftW := 50
	if leftW > m.width-20 {
		leftW = m.width / 2
	}
	m.sandbox.table.SetWidth(leftW - 4)
	m.rules.table.SetWidth(m.width - leftW - 4)
	m.mounts.table.SetWidth(m.width - leftW - 4)
	m.global.table.SetWidth(m.width - 4)
	m.build.table.SetWidth(m.width - 4)
	if m.hasEnv {
		m.sandbox.rebuild(m)
		m.global.refresh(m)
		m.build.refresh(m)
	}
}

func (m *Model) tableViewHeight() int {
	h := m.height - 1 - 1 - 1
	if m.topTab == tabSandboxes {
		h--
	}
	if h < 3 {
		h = 3
	}
	return h
}

// ---- View ----

func (m *Model) View() string {
	if m.width == 0 {
		return "starting…"
	}
	gwColor := cGrey
	switch m.gateway {
	case "running":
		gwColor = cGreen
	case "stopped":
		gwColor = cRed
	}
	title := stBold.Render("Agent Sandbox")
	gw := lipgloss.NewStyle().Foreground(gwColor).Render("gateway: " + m.gateway)
	topbar := lipgloss.JoinHorizontal(lipgloss.Left, title,
		strings.Repeat(" ", max(1, m.width-dispWidth(title)-dispWidth(gw))), gw)
	tabs := m.renderTabBar()
	var body string
	switch m.topTab {
	case tabSandboxes:
		body = m.renderSandboxesBody()
	case tabGlobal:
		// top bar(1) + tab bar(1) = y=2; table flush left (no in-body title).
		m.global.table.SetOrigin(0, 2)
		body = m.global.View(m.width, m.tableViewHeight())
	case tabBuild:
		m.build.table.SetOrigin(0, 2)
		body = m.build.View(m.width, m.tableViewHeight())
	}
	keybar := m.renderKeyBar()
	out := lipgloss.JoinVertical(lipgloss.Left, topbar, tabs, body, keybar)
	if len(m.overlays) > 0 {
		out = m.topOverlay().view(m.width, m.height, out)
	}
	if m.notify != "" && time.Since(m.notifyAt) < 4*time.Second {
		out = lipgloss.JoinVertical(lipgloss.Left, out, stDim.Render(m.notify))
	}
	return out
}

var activeTabStyle = lipgloss.NewStyle().Bold(true).Background(cCyan).Foreground(cBlack)
var activeTabUnfocusedStyle = lipgloss.NewStyle().Bold(true).Foreground(cCyan)
var inactiveTabStyle = lipgloss.NewStyle().Foreground(cDim)

// renderTabBar renders the top (parent) tab bar. The active tab gets the cyan
// pill ONLY when this bar has focus; when unfocused it is bold cyan without a
// background, so the user can see which bar (parent vs child) holds focus.
func (m *Model) renderTabBar() string {
	focused := m.focus == focusTopTabs
	var parts []string
	for i, name := range topTabNames {
		s := " " + name + " "
		if topTab(i) == m.topTab {
			if focused {
				s = activeTabStyle.Render(s)
			} else {
				s = activeTabUnfocusedStyle.Render(s)
			}
		} else {
			s = inactiveTabStyle.Render(s)
		}
		parts = append(parts, s)
	}
	return strings.Join(parts, " ")
}

func (m *Model) renderSandboxesBody() string {
	leftW := 50
	if leftW > m.width-20 {
		leftW = m.width / 2
	}
	sb := m.sandbox.View(leftW-2, m.tableViewHeight())
	sbBox := lipgloss.NewStyle().Border(lipgloss.RoundedBorder()).BorderForeground(cCyan).Width(leftW - 2).Render(sb)
	subTabs := m.renderRightTabBar()
	var content string
	switch m.rightTab {
	case rtNetlog:
		content = lipgloss.NewStyle().Foreground(cGrey).Padding(0, 1).Render("Network Log — pending backend support.")
	case rtRules:
		// right pane starts after the sandbox box (leftW) + 1 space; header at
		// top bar(1)+tab bar(1)+sub-tab bar(1) = y=3.
		m.rules.table.SetOrigin(leftW+1, 3)
		content = m.rules.View(m.width-leftW-2, m.tableViewHeight()-1)
	case rtMounts:
		m.mounts.table.SetOrigin(leftW+1, 3)
		content = m.mounts.View(m.width-leftW-2, m.tableViewHeight()-1)
	}
	right := lipgloss.JoinVertical(lipgloss.Left, subTabs, content)
	return lipgloss.JoinHorizontal(lipgloss.Top, sbBox, " ", right)
}

func (m *Model) renderRightTabBar() string {
	focused := m.focus == focusRightTabs
	var parts []string
	for i, name := range rightTabNames {
		s := " " + name + " "
		if rightTab(i) == m.rightTab {
			if focused {
				s = activeTabStyle.Render(s)
			} else {
				s = activeTabUnfocusedStyle.Render(s)
			}
		} else {
			s = inactiveTabStyle.Render(s)
		}
		parts = append(parts, s)
	}
	return strings.Join(parts, " ")
}

func (m *Model) renderKeyBar() string {
	left := m.keybarLeft()
	right := stDim.Render("ctrl-c:exit  /:search  ::cmd  esc:back")
	gap := max(1, m.width-dispWidth(left)-dispWidth(right))
	return left + strings.Repeat(" ", gap) + right
}

func (m *Model) keybarLeft() string {
	if m.topTab == tabBuild {
		return stDim.Render("b:build  r:rebuild  R:rebuild-all  l:log")
	}
	if m.topTab == tabGlobal {
		return stDim.Render("a:add  e:edit  d:delete  (click heading to sort)")
	}
	if m.focus == focusTable && m.rightTab == rtRules {
		return stDim.Render("a:add  e:edit  d:delete  space:toggle  A:toggle all")
	}
	if m.focus == focusTable && m.rightTab == rtMounts {
		return stDim.Render("/:filter  esc:back")
	}
	if m.focus == focusSandboxList {
		return stDim.Render("enter:start  x:stop  e:exec  D:remove  i:info  n:new  r:refresh")
	}
	return stDim.Render("enter:start  x:stop  e:exec  D:remove  i:info  n:new  r:refresh")
}

func (m *Model) notifyf(format string, a ...interface{}) {
	m.notify = fmt.Sprintf(format, a...)
	m.notifyAt = time.Now()
}

func (m *Model) cmdHint() string {
	return "build <sandbox-base|harness <H>|project <P>> · gateway start|stop|restart · gc_instances · image prune · status"
}

func (m *Model) handleSearch(needle string) {
	needle = strings.ToLower(strings.TrimSpace(needle))
	if m.topTab == tabSandboxes && m.rightTab == rtMounts {
		m.mounts.needle = needle
		m.mounts.refresh(m)
		return
	}
	m.sandbox.filter = needle
	m.sandbox.rebuild(m)
	m.sandboxFocus()
}

// ---- admin ----

func (m *Model) runAdmin(line string) tea.Cmd {
	cmd := admin.Parse(line)
	if cmd == nil {
		m.notifyf("unknown command: %q", line)
		return nil
	}
	if cmd.Stream {
		o, cmd := newBuildLogOverlayJobs([][]string{cmd.Argv}, cmd.Description)
		m.pushOverlay(o)
		return cmd
	}
	if cmd.Confirm {
		c := cmd
		m.pushOverlay(&confirmOverlay{
			title: cmd.Description,
			body:  "",
			onYes: func() tea.Cmd { return m.runAdminCmd(c) },
		})
		return nil
	}
	return m.runAdminCmd(cmd)
}

func (m *Model) runAdminCmd(cmd *admin.Cmd) tea.Cmd {
	return func() tea.Msg {
		ok, out := admin.Run(cmd)
		sev := "info"
		if !ok {
			sev = "error"
		}
		text := out
		if text == "" {
			if ok {
				text = "done"
			} else {
				text = "failed"
			}
		}
		// gateway-affecting commands refresh the indicator
		if strings.HasPrefix(cmd.Description, "gateway") {
			// posted back as a gateway reload via the result handler
		}
		return actionResultMsg{text: text, severity: sev}
	}
}

// ---- overlay plumbing ----

type overlay interface {
	update(msg tea.Msg) (overlay, tea.Cmd, bool) // (next, cmd, done)
	view(w, h int, behind string) string
}

func (m *Model) topOverlay() overlay {
	if len(m.overlays) == 0 {
		return nil
	}
	return m.overlays[len(m.overlays)-1]
}

func (m *Model) pushOverlay(o overlay) { m.overlays = append(m.overlays, o) }

func (m *Model) popOverlay() {
	if len(m.overlays) > 0 {
		m.overlays = m.overlays[:len(m.overlays)-1]
	}
}

func (m *Model) updateOverlay(msg tea.Msg) tea.Cmd {
	o := m.topOverlay()
	if o == nil {
		return nil
	}
	next, cmd, done := o.update(msg)
	if done {
		m.popOverlay()
		// after a modal closes, focus the previously-focused table
		if m.focus == focusTopTabs {
			// keep on tabs
		} else {
			m.activeTable().ensureCursor()
		}
	} else if next != nil {
		m.overlays[len(m.overlays)-1] = next
	}
	return cmd
}

func (m *Model) focusOverlayInput() tea.Cmd {
	if o, ok := m.topOverlay().(interface{ focusCmd() tea.Cmd }); ok {
		return o.focusCmd()
	}
	return nil
}

// ---- sandbox actions ----

func (m *Model) tableAction(key string) tea.Cmd {
	if m.topTab == tabSandboxes && m.focus == focusTable && m.rightTab == rtRules {
		return m.rules.action(m, key)
	}
	if m.topTab == tabGlobal {
		return m.global.action(m, key)
	}
	if m.topTab == tabBuild {
		return m.build.action(m, key)
	}
	return m.sandboxAction(key)
}

func (m *Model) sandboxKeys(k tea.KeyMsg) tea.Cmd {
	key := k.String()
	viewH := m.tableViewHeight()
	t := m.sandbox.table
	switch key {
	case "up":
		if t.atTop() {
			m.focus = focusTopTabs
			return nil
		}
		t.Move(-1, viewH)
	case "down":
		if t.atBottom() {
			return nil
		}
		t.Move(1, viewH)
	case "right":
		m.focus = focusRightTabs
		return nil
	case "left":
		m.focus = focusTopTabs
		return nil
	case "pageup":
		t.Page(-1, viewH)
	case "pagedown":
		t.Page(1, viewH)
	default:
		return m.sandboxAction(key)
	}
	return nil
}

func (m *Model) sandboxAction(key string) tea.Cmd {
	row := m.sandbox.selected()
	switch key {
	case "enter":
		if row == nil {
			return nil
		}
		if row.Status == sandbox.Running {
			return m.execSandbox(row.Profile)
		}
		return m.startSandbox(row.Profile)
	case "x":
		if row == nil {
			return nil
		}
		p := row.Profile
		return func() tea.Msg {
			ok, out := sandbox.Stop(p)
			text := out
			if text == "" {
				if ok {
					text = "stopped"
				} else {
					text = "failed"
				}
			}
			return actionResultMsg{text: text}
		}
	case "e":
		if row == nil {
			return nil
		}
		return m.execSandbox(row.Profile)
	case "D":
		if row == nil {
			return nil
		}
		p := row.Profile
		m.pushOverlay(&confirmOverlay{
			title: "remove sandbox '" + row.Profile.ProjectName + "'?",
			body:  "This stops + removes the container and unregisters the profile.",
			onYes: func() tea.Cmd {
				return func() tea.Msg {
					ok, out := sandbox.Remove(p)
					text := out
					if text == "" {
						if ok {
							text = "removed"
						} else {
							text = "failed"
						}
					}
					return actionResultMsg{text: text}
				}
			},
		})
		return nil
	case "i":
		if row == nil {
			return nil
		}
		info := sandbox.Info(row.Profile)
		m.pushOverlay(&infoOverlay{info: info})
		return nil
	case "n":
		m.pushOverlay(newCreateSandboxOverlay(m))
		return nil
	case "r":
		return tea.Batch(loadStatusCmd(), loadGatewayCmd())
	}
	return nil
}

func (m *Model) startSandbox(p state.Profile) tea.Cmd {
	argv := sandbox.StartArgv(p)
	cmd := fmt.Sprintf("cd %s && %s", p.ProjectPath, strings.Join(argv, " "))
	ok, tool := clipboard.Copy(cmd)
	if ok {
		m.notifyf("copied (%s): %s", tool, cmd)
	} else {
		m.notifyf("%s\ncommand: %s", tool, cmd)
	}
	return nil
}

func (m *Model) execSandbox(p state.Profile) tea.Cmd {
	argv := sandbox.ExecArgv(p)
	if argv == nil {
		m.notifyf("no running container to exec into")
		return nil
	}
	cmd := strings.Join(argv, " ")
	ok, tool := clipboard.Copy(cmd)
	if ok {
		m.notifyf("copied (%s): %s", tool, cmd)
	} else {
		m.notifyf("%s\ncommand: %s", tool, cmd)
	}
	return nil
}

func (m *Model) syncRightPanes() {
	row := m.sandbox.selected()
	pid := ""
	if row != nil {
		pid = row.Profile.ID
	}
	m.rules.setProject(m, pid)
	m.mounts.setProfile(m, pid)
}

// ExitCode reports the process exit code (42 for handover).
func (m *Model) ExitCode() int { return m.exitCode }

var _ = clipboard.Copy
