package ui

import (
	"bufio"
	"fmt"
	"os"
	"os/exec"
	"strings"

	"github.com/charmbracelet/bubbles/textinput"
	"github.com/charmbracelet/bubbles/viewport"
	tea "github.com/charmbracelet/bubbletea"
	"github.com/charmbracelet/lipgloss"

	"agent-sandbox-tui/internal/clipboard"
	"agent-sandbox-tui/internal/sandbox"
	"agent-sandbox-tui/internal/state"
)

// modalBox centres a bordered box with a title over the screen content.
func modalBox(title, content string, width int, behind string) string {
	w := width
	if w > 76 {
		w = 76
	}
	if w < 40 {
		w = 40
	}
	box := lipgloss.NewStyle().
		Border(lipgloss.RoundedBorder()).
		BorderForeground(cCyan).
		Padding(1, 2).
		Width(w).
		Render(lipgloss.JoinVertical(lipgloss.Left,
			lipgloss.NewStyle().Bold(true).Render(title), "", content))
	return lipgloss.Place(lipgloss.Width(behind), lipgloss.Height(behind),
		lipgloss.Center, lipgloss.Center, box)
}

// ---- input overlay (search / command) ----

type inputOverlay struct {
	title  string
	hint   string
	ti     textinput.Model
	submit func(string) tea.Cmd
}

func newInputOverlay(title, hint string, submit func(string) tea.Cmd) *inputOverlay {
	ti := textinput.New()
	ti.Placeholder = hint
	ti.Focus()
	ti.CharLimit = 256
	ti.Width = 60
	return &inputOverlay{title: title, hint: hint, ti: ti, submit: submit}
}

func (o *inputOverlay) focusCmd() tea.Cmd { return textinput.Blink }

func (o *inputOverlay) update(msg tea.Msg) (overlay, tea.Cmd, bool) {
	if k, ok := msg.(tea.KeyMsg); ok {
		switch k.String() {
		case "esc", "escape":
			return o, nil, true
		case "enter":
			val := o.ti.Value()
			cmd := o.submit(val)
			return o, cmd, true
		}
	}
	var cmd tea.Cmd
	o.ti, cmd = o.ti.Update(msg)
	return o, cmd, false
}

func (o *inputOverlay) view(w, h int, behind string) string {
	content := o.ti.View()
	return modalBox(o.title, content, w, behind)
}

// ---- help overlay ----

type helpOverlay struct{}

const helpText = `Sandboxes
  enter:start  x:stop  e:exec  D:remove  i:info  n:new  r:refresh

Global rules
  a:add  e:edit  d:delete  (click a heading to sort)

Build
  b:build  r:rebuild  R:rebuild-all  l:log

Right-pane rules
  a:add  e:edit  d:delete  space:toggle  A:toggle all

General
  /:search  ::command  ?:help  ctrl-c:exit  tab:focus  arrows:navigate
(any key closes this help)`

func (o *helpOverlay) update(msg tea.Msg) (overlay, tea.Cmd, bool) {
	if _, ok := msg.(tea.KeyMsg); ok {
		return o, nil, true
	}
	if _, ok := msg.(tea.MouseMsg); ok {
		return o, nil, true
	}
	return o, nil, false
}

func (o *helpOverlay) view(w, h int, behind string) string {
	return modalBox("help", helpText, w, behind)
}

// ---- confirm overlay ----

type confirmOverlay struct {
	title string
	body  string
	onYes func() tea.Cmd
}

func (o *confirmOverlay) update(msg tea.Msg) (overlay, tea.Cmd, bool) {
	if k, ok := msg.(tea.KeyMsg); ok {
		switch k.String() {
		case "y":
			cmd := o.onYes()
			return o, cmd, true
		case "n", "esc", "escape":
			return o, nil, true
		}
	}
	return o, nil, false
}

func (o *confirmOverlay) view(w, h int, behind string) string {
	content := o.body
	if content != "" {
		content += "\n\n"
	}
	content += stDim.Render("y: yes    n/esc: no")
	return modalBox(o.title, content, w, behind)
}

// ---- sandbox info overlay ----

type infoOverlay struct{ info map[string]string }

func (o *infoOverlay) update(msg tea.Msg) (overlay, tea.Cmd, bool) {
	if k, ok := msg.(tea.KeyMsg); ok {
		if k.String() == "esc" || k.String() == "escape" || k.String() == "enter" || k.String() == "q" {
			return o, nil, true
		}
	}
	return o, nil, false
}

func (o *infoOverlay) view(w, h int, behind string) string {
	var lines []string
	for _, k := range []string{"harness", "container", "status", "image", "net", "last_started"} {
		lines = append(lines, padRight(k, 14)+o.info[k])
	}
	lines = append(lines, "", stDim.Render("esc: back"))
	return modalBox("info", strings.Join(lines, "\n"), w, behind)
}

func padRight(s string, n int) string {
	if len(s) >= n {
		return s + " "
	}
	return s + strings.Repeat(" ", n-len(s))
}

// ---- multi-input form (rule add/edit) ----

type formOverlay struct {
	title   string
	labels  []string
	inputs  []textinput.Model
	idx     int
	status  string
	submit  func([]string) tea.Cmd
}

func newFormOverlay(title string, labels, values []string, submit func([]string) tea.Cmd) *formOverlay {
	o := &formOverlay{title: title, labels: labels, submit: submit}
	for i := range labels {
		ti := textinput.New()
		ti.CharLimit = 256
		ti.Width = 40
		if i < len(values) {
			ti.SetValue(values[i])
		}
		o.inputs = append(o.inputs, ti)
	}
	if len(o.inputs) > 0 {
		o.inputs[0].Focus()
	}
	return o
}

func (o *formOverlay) focusCmd() tea.Cmd { return textinput.Blink }

func (o *formOverlay) update(msg tea.Msg) (overlay, tea.Cmd, bool) {
	if k, ok := msg.(tea.KeyMsg); ok {
		switch k.String() {
		case "esc", "escape":
			return o, nil, true
		case "enter":
			o.idx++
			if o.idx >= len(o.inputs) {
				vals := make([]string, len(o.inputs))
				for i := range o.inputs {
					vals[i] = o.inputs[i].Value()
				}
				return o, o.submit(vals), true
			}
			for i := range o.inputs {
				if i == o.idx {
					o.inputs[i].Focus()
				} else {
					o.inputs[i].Blur()
				}
			}
			return o, textinput.Blink, false
		case "tab":
			o.idx = (o.idx + 1) % len(o.inputs)
			for i := range o.inputs {
				if i == o.idx {
					o.inputs[i].Focus()
				} else {
					o.inputs[i].Blur()
				}
			}
			return o, textinput.Blink, false
		}
	}
	var cmd tea.Cmd
	o.inputs[o.idx], cmd = o.inputs[o.idx].Update(msg)
	return o, cmd, false
}

func (o *formOverlay) view(w, h int, behind string) string {
	var lines []string
	for i, label := range o.labels {
		lines = append(lines, label)
		lines = append(lines, o.inputs[i].View())
	}
	lines = append(lines, "", stDim.Render("enter:next/save   tab:next field   esc:cancel"))
	return modalBox(o.title, strings.Join(lines, "\n"), w, behind)
}

// ---- rule form overlays ----

// newRuleFormOverlay builds the per-project rule add/edit form.
func newRuleFormOverlay(editing bool, kind, entry, ports string, onSave func(kind, full string) tea.Cmd) *formOverlay {
	title := "add rule - project"
	if editing {
		title = "edit rule - project"
	}
	return newFormOverlay(title,
		[]string{"type    (d)omain  (i)p  (c)idr", "entry", "ports"},
		[]string{kind, entry, ports},
		func(vals []string) tea.Cmd {
			k := normalizeKindInput(vals[0])
			entry := strings.TrimSpace(vals[1])
			ports := strings.TrimSpace(vals[2])
			if entry == "" {
				return func() tea.Msg { return actionResultMsg{text: "entry is empty"} }
			}
			full := entry
			if ports != "" {
				full = entry + ":" + ports
			}
			return onSave(k, full)
		})
}

// newGlobalRuleFormOverlay builds the global baseline rule add/edit form.
func newGlobalRuleFormOverlay(editing bool, kind, entry, ports, category string, onSave func(kind, full, cat string) tea.Cmd) *formOverlay {
	title := "add baseline rule"
	if editing {
		title = "edit baseline rule"
	}
	return newFormOverlay(title,
		[]string{"type: domain / ip / ip-cidr", "entry", "ports", "category (blank = catch-all)"},
		[]string{kind, entry, ports, category},
		func(vals []string) tea.Cmd {
			k := normalizeKindInput(vals[0])
			entry := strings.TrimSpace(vals[1])
			ports := strings.TrimSpace(vals[2])
			cat := strings.TrimSpace(vals[3])
			if entry == "" {
				return func() tea.Msg { return actionResultMsg{text: "entry is empty"} }
			}
			full := entry
			if ports != "" {
				full = entry + ":" + ports
			}
			return onSave(k, full, cat)
		})
}

func normalizeKindInput(s string) string {
	s = strings.ToLower(strings.TrimSpace(s))
	switch s {
	case "d", "domain":
		return "domain"
	case "i", "ip", "c", "ip-cidr":
		return "ip"
	}
	return s
}

// ---- create sandbox overlay ----

type createSandboxOverlay struct {
	ti       textinput.Model // folder
	harness  string
	egress   bool
	ipv6     bool
	idx      int // 0=folder,1=harness,2=egress,3=ipv6
	err      string
	m        *Model
}

func newCreateSandboxOverlay(m *Model) *createSandboxOverlay {
	ti := textinput.New()
	ti.Placeholder = "/home/user/my_project/..."
	ti.Focus()
	ti.CharLimit = 512
	ti.Width = 50
	return &createSandboxOverlay{ti: ti, harness: "pi", egress: true, m: m}
}

func (o *createSandboxOverlay) focusCmd() tea.Cmd { return textinput.Blink }

func (o *createSandboxOverlay) update(msg tea.Msg) (overlay, tea.Cmd, bool) {
	if k, ok := msg.(tea.KeyMsg); ok {
		key := k.String()
		switch key {
		case "esc", "escape":
			return o, nil, true
		case "enter":
			if o.idx == 0 {
				o.idx = 1
				o.ti.Blur()
				return o, nil, false
			}
			cmd, done := o.create()
			return o, cmd, done
		case "tab":
			o.idx = (o.idx + 1) % 4
			if o.idx == 0 {
				o.ti.Focus()
			} else {
				o.ti.Blur()
			}
			return o, textinput.Blink, false
		case " ":
			if o.idx == 2 {
				o.egress = !o.egress
			} else if o.idx == 3 {
				o.ipv6 = !o.ipv6
			}
			return o, nil, false
		case "up", "down":
			// toggle between fields crudely
		}
		if o.idx == 0 {
			var cmd tea.Cmd
			o.ti, cmd = o.ti.Update(msg)
			return o, cmd, false
		}
	}
	if o.idx == 0 {
		var cmd tea.Cmd
		o.ti, cmd = o.ti.Update(msg)
		return o, cmd, false
	}
	return o, nil, false
}

// create validates the folder, registers the profile, and copies the start
// command to the clipboard (the user pastes it into their own console to start
// the container — same path as enter:start / e:exec). Returns (cmd, done):
// done is false when validation failed so the overlay stays open.
func (o *createSandboxOverlay) create() (tea.Cmd, bool) {
	folder := strings.TrimSpace(o.ti.Value())
	if folder == "" {
		o.err = "project folder is required"
		return nil, false
	}
	info, err := os.Stat(folder)
	if err != nil || !info.IsDir() {
		o.err = "not a directory: " + folder
		return nil, false
	}
	if o.m.hasEnv && state.InsideSandboxDir(folder, o.m.env) {
		o.err = folder + " is inside the sandbox folder (no-go area)"
		return nil, false
	}
	o.err = ""
	flags := state.Flags{IPv6: o.ipv6, BypassEgress: !o.egress}
	prof := state.Register(folder, o.harness, flags)
	argv := sandbox.StartArgv(prof)
	cmd := fmt.Sprintf("cd %s && %s", prof.ProjectPath, strings.Join(argv, " "))
	ok, tool := clipboard.Copy(cmd)
	var msg string
	if ok {
		msg = fmt.Sprintf("created %s; copied (%s): %s", prof.ProjectName, tool, cmd)
	} else {
		msg = fmt.Sprintf("created %s; %s\ncommand: %s", prof.ProjectName, tool, cmd)
	}
	return tea.Batch(
		func() tea.Msg { return actionResultMsg{text: msg} },
		func() tea.Msg { return reloadRowsMsg{} },
	), true
}

func (o *createSandboxOverlay) view(w, h int, behind string) string {
	check := func(on bool, label string) string {
		mark := "[ ]"
		if on {
			mark = "[x]"
		}
		return mark + " " + label
	}
	lines := []string{
		"project folder",
		o.ti.View(),
		"harness: " + o.harness,
		check(o.egress, "egress gateway (use the egress gateway + network rules)"),
		check(o.ipv6, "ipv6"),
		"",
		stDim.Render("enter:create   tab:next   space:toggle   esc:cancel"),
	}
	if o.err != "" {
		lines = append([]string{fg(o.err, cRed)}, lines...)
	}
	return modalBox("create sandbox", strings.Join(lines, "\n"), w, behind)
}

// ---- build log overlay (streaming) ----

type buildLogOverlay struct {
	jobs     [][]string
	lines    []string
	viewport viewport.Model
	ch       chan tea.Msg
	done     bool
	ok       bool
	title    string
}

func newBuildLogOverlayRaw(argv []string, title string) (overlay, tea.Cmd) {
	return newBuildLogOverlayJobs([][]string{argv}, title)
}

func newBuildLogOverlayJobs(jobs [][]string, title string) (overlay, tea.Cmd) {
	if title == "" {
		title = "BUILD LOG"
	}
	vp := viewport.New(86, 16)
	o := &buildLogOverlay{jobs: jobs, viewport: vp, ch: make(chan tea.Msg, 1024), title: title}
	go o.stream()
	return o, o.nextCmd()
}

func (o *buildLogOverlay) stream() {
	ok := true
	for i, argv := range o.jobs {
		o.ch <- buildLogLineMsg{line: "job " + intToStr(i+1) + "/" + intToStr(len(o.jobs)) + ": " + strings.Join(argv, " ")}
		c := exec.Command(argv[0], argv[1:]...)
		pipe, err := c.StdoutPipe()
		if err != nil {
			o.ch <- buildLogLineMsg{line: "failed to start: " + err.Error()}
			ok = false
			continue
		}
		c.Stderr = c.Stdout
		if err := c.Start(); err != nil {
			o.ch <- buildLogLineMsg{line: "failed to start: " + err.Error()}
			ok = false
			continue
		}
		sc := bufio.NewScanner(pipe)
		sc.Buffer(make([]byte, 0, 64*1024), 1024*1024)
		for sc.Scan() {
			o.ch <- buildLogLineMsg{line: sc.Text()}
		}
		if err := c.Wait(); err != nil {
			o.ch <- buildLogLineMsg{line: "exit: " + err.Error()}
			ok = false
		} else {
			o.ch <- buildLogLineMsg{line: "ok"}
		}
	}
	o.ch <- buildLogDoneMsg{ok: ok}
	close(o.ch)
}

func (o *buildLogOverlay) nextCmd() tea.Cmd {
	return func() tea.Msg {
		msg, ok := <-o.ch
		if !ok {
			return nil
		}
		return msg
	}
}

func (o *buildLogOverlay) update(msg tea.Msg) (overlay, tea.Cmd, bool) {
	if k, ok := msg.(tea.KeyMsg); ok {
		if k.String() == "esc" || k.String() == "escape" {
			return o, nil, true
		}
	}
	// pass to viewport for scrolling
	var cmd tea.Cmd
	o.viewport, cmd = o.viewport.Update(msg)
	return o, cmd, false
}

func (o *buildLogOverlay) view(w, h int, behind string) string {
	status := stDim.Render("esc: close")
	content := lipgloss.JoinVertical(lipgloss.Left, o.viewport.View(), status)
	box := lipgloss.NewStyle().Border(lipgloss.RoundedBorder()).BorderForeground(cCyan).Padding(0, 1).Width(90).Render(content)
	return lipgloss.Place(lipgloss.Width(behind), lipgloss.Height(behind), lipgloss.Center, lipgloss.Bottom, box)
}

// (Position constant Bottom is used above for the build-log vertical placement.)

func intToStr(n int) string {
	if n == 0 {
		return "0"
	}
	neg := false
	if n < 0 {
		neg = true
		n = -n
	}
	var b []byte
	for n > 0 {
		b = append([]byte{byte('0' + n%10)}, b...)
		n /= 10
	}
	if neg {
		return "-" + string(b)
	}
	return string(b)
}
