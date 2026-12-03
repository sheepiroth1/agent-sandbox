package ui

import (
	"fmt"
	"strings"

	tea "github.com/charmbracelet/bubbletea"

	"agent-sandbox-tui/internal/allowlist"
	"agent-sandbox-tui/internal/images"
	"agent-sandbox-tui/internal/mounts"
	"agent-sandbox-tui/internal/sandbox"
	"agent-sandbox-tui/internal/state"
)

// ---- sandbox list ----

type sandboxScreen struct {
	table  *Table
	rows   []sandbox.Row
	filter string
}

func newSandboxScreen(m *Model) *sandboxScreen {
	s := &sandboxScreen{table: NewTable([]tableCol{
		{Key: "icon", Title: " ", Base: 1, Fixed: true},
		{Key: "project", Title: "PROJECT", Base: 8, Weight: 1},
		{Key: "harness", Title: "HARNESS", Base: 7, Weight: 1},
	})}
	return s
}

func (s *sandboxScreen) setRows(rows []sandbox.Row) {
	s.rows = rows
}

var statusIcon = map[string]string{
	sandbox.Running: "▶", sandbox.Stopped: "■", sandbox.Creating: "◐", sandbox.None: "■",
}
var statusColor = map[string]lipglossColor{
	sandbox.Running: cGreen, sandbox.Stopped: cRed, sandbox.Creating: cYellow, sandbox.None: cRed,
}

func (s *sandboxScreen) rebuild(m *Model) {
	pjw := s.table.ColWidth("project")
	hw := s.table.ColWidth("harness")
	var rows []tableRow
	for _, r := range s.rows {
		if s.filter != "" && !strings.Contains(strings.ToLower(r.Profile.ProjectName), s.filter) {
			continue
		}
		col := statusColor[r.Status]
		icon := fg(statusIcon[r.Status], col)
		proj := colorLines(wrapCell(r.Profile.ProjectName, pjw), col)
		harn := colorLines(wrapCell(r.Profile.Harness, hw), col)
		height := max(lineCount(proj), lineCount(harn), 1)
		rows = append(rows, tableRow{Cells: []string{icon, proj, harn}, Height: height})
	}
	if len(rows) == 0 {
		rows = []tableRow{{Cells: []string{"", stDim.Render("no sandboxes — press n"), ""}, Height: 1}}
	}
	s.table.SetRows(rows)
}

func (s *sandboxScreen) selected() *sandbox.Row {
	idx := s.table.Cursor
	if idx < 0 || idx >= len(s.rows) {
		return nil
	}
	// map visible index back to source rows respecting filter
	vis := 0
	for i := range s.rows {
		if s.filter != "" && !strings.Contains(strings.ToLower(s.rows[i].Profile.ProjectName), s.filter) {
			continue
		}
		if vis == idx {
			return &s.rows[i]
		}
		vis++
	}
	return nil
}

func (s *sandboxScreen) View(w, h int) string {
	return s.table.Render(w, h)
}

// ---- per-project rules ----

type rulesScreen struct {
	table     *Table
	bounds    []allowlist.Bound
	rowBound  []int
	expanded  map[string]bool
	projectID string
	sortCol   string
	sortRev   bool
}

func newRulesScreen(m *Model) *rulesScreen {
	r := &rulesScreen{
		table: NewTable([]tableCol{
			{Key: "arrow", Title: " ", Base: 1, Fixed: true},
			{Key: "SOURCE", Title: "SOURCE", Base: 9, Fixed: true},
			{Key: "ENTRY", Title: "ENTRY", Base: 24, Weight: 2},
			{Key: "PORTS", Title: "PORTS", Base: 10, Fixed: true},
			{Key: "FILE", Title: "FILE", Base: 18, Weight: 1},
		}),
		expanded: map[string]bool{},
		sortCol:  "ENTRY",
	}
	r.table.Sortable = true
	r.table.SortCol = "ENTRY"
	return r
}

func (r *rulesScreen) setProject(m *Model, pid string) {
	if pid == r.projectID {
		return
	}
	r.projectID = pid
	r.load(m)
}

func (r *rulesScreen) load(m *Model) {
	if !m.hasEnv || r.projectID == "" {
		r.bounds = nil
		r.table.SetRows(nil)
		return
	}
	r.bounds = allowlist.BoundsFor(m.env, r.projectID)
	r.render(m)
}

func colValue(rule *allowlist.Rule, col string) string {
	switch col {
	case "SOURCE":
		return rule.Source
	case "ENTRY":
		return rule.Host
	case "PORTS":
		return rule.Ports
	case "FILE":
		return allowlist.FileFor(rule)
	}
	return ""
}

func (r *rulesScreen) render(m *Model) {
	rev := r.sortRev
	// sort bounds by superset's col value
	bounds := append([]allowlist.Bound(nil), r.bounds...)
	sortBounds(bounds, func(b *allowlist.Bound) string {
		v := colValue(&b.Superset, r.sortCol)
		return strings.ToLower(v)
	}, rev)
	r.table.SortCol = r.sortCol
	r.table.SortRev = rev

	ew := r.table.ColWidth("ENTRY")
	fw := r.table.ColWidth("FILE")
	var rows []tableRow
	r.rowBound = r.rowBound[:0]
	for _, b := range bounds {
		realIdx := indexOfBound(r.bounds, b.ID())
		if b.IsMulti() && r.expanded[b.ID()] {
			members := append([]allowlist.Rule(nil), b.Members...)
			sortRules(members, func(rule *allowlist.Rule) string {
				return strings.ToLower(colValue(rule, r.sortCol))
			}, rev)
			highlight := b.Superset.Host
			if strings.HasPrefix(highlight, "*.") {
				highlight = highlight[2:]
			}
			for i, mem := range members {
				arrow := " "
				if i == 0 {
					arrow = "▼"
				}
				row := r.memberRow(&mem, arrow, highlight, ew, fw, true)
				rows = append(rows, row)
				r.rowBound = append(r.rowBound, realIdx)
			}
		} else {
			arrow := " "
			if b.IsMulti() {
				arrow = "▶"
			}
			row := r.memberRow(&b.Superset, arrow, "", ew, fw, false)
			rows = append(rows, row)
			r.rowBound = append(r.rowBound, realIdx)
		}
	}
	r.table.SetRows(rows)
}

func (r *rulesScreen) memberRow(rule *allowlist.Rule, arrow, highlight string, ew, fw int, colored bool) tableRow {
	src := stDim.Render(rule.Source)
	if colored {
		src = fg(rule.Source, cCyan)
	}
	entry := wrapHost(rule.Host, ew, highlight)
	fileCell := wrapCell(allowlist.FileFor(rule), fw)
	ports := rule.Ports
	if ports == "" {
		ports = "-"
	}
	if colored {
		entry = colorLinesKeepBold(entry, cCyan)
		fileCell = colorLines(fileCell, cCyan)
		ports = fg(ports, cCyan)
		arrow = fg(arrow, cCyan)
	}
	height := max(lineCount(entry), lineCount(fileCell), 1)
	return tableRow{Cells: []string{arrow, src, entry, ports, fileCell}, Height: height}
}

func (r *rulesScreen) View(w, h int) string {
	return r.table.Render(w, h)
}

func (r *rulesScreen) sortBy(key string) {
	if key != "SOURCE" && key != "ENTRY" && key != "PORTS" && key != "FILE" {
		return
	}
	if r.sortCol == key {
		r.sortRev = !r.sortRev
	} else {
		r.sortCol = key
		r.sortRev = false
	}
}

func (r *rulesScreen) action(m *Model, key string) tea.Cmd {
	switch key {
	case " ":
		if len(r.rowBound) == 0 {
			return nil
		}
		idx := r.table.Cursor
		if idx < 0 || idx >= len(r.rowBound) {
			return nil
		}
		bi := r.rowBound[idx]
		if bi < 0 || bi >= len(r.bounds) {
			return nil
		}
		b := r.bounds[bi]
		if !b.IsMulti() {
			return nil
		}
		if r.expanded[b.ID()] {
			delete(r.expanded, b.ID())
		} else {
			r.expanded[b.ID()] = true
		}
		r.render(m)
		return nil
	case "A":
		anyCollapsed := false
		for i := range r.bounds {
			if r.bounds[i].IsMulti() && !r.expanded[r.bounds[i].ID()] {
				anyCollapsed = true
				break
			}
		}
		for i := range r.bounds {
			if r.bounds[i].IsMulti() {
				if anyCollapsed {
					r.expanded[r.bounds[i].ID()] = true
				} else {
					delete(r.expanded, r.bounds[i].ID())
				}
			}
		}
		if anyCollapsed {
			m.notifyf("expanded bound(s)")
		} else {
			m.notifyf("collapsed bound(s)")
		}
		r.render(m)
		return nil
	case "a":
		if r.projectID == "" {
			m.notifyf("select a sandbox first")
			return nil
		}
		pid := r.projectID
		m.pushOverlay(newRuleFormOverlay(false, "", "", "", func(kind, full string) tea.Cmd {
			allowlist.AddProject(m.env, pid, kind, full)
			r.load(m)
			m.notifyf("rule added")
			return nil
		}))
		return nil
	case "e":
		rule := r.selectedRule()
		if rule == nil || rule.Source != "project" {
			m.notifyf("baseline rows are edited in the Network Rules (Global) tab")
			return nil
		}
		pid := r.projectID
		old := rule.Raw
		entry, ports := splitRaw(rule.Raw)
		kind := rule.Kind
		m.pushOverlay(newRuleFormOverlay(true, kind, entry, ports, func(k, full string) tea.Cmd {
			allowlist.EditProject(m.env, pid, k, old, full)
			r.load(m)
			m.notifyf("rule updated")
			return nil
		}))
		return nil
	case "d":
		rule := r.selectedRule()
		if rule == nil || rule.Source != "project" {
			m.notifyf("baseline rows are edited in the Network Rules (Global) tab")
			return nil
		}
		pid := r.projectID
		allowlist.DeleteProject(m.env, pid, rule.Kind, rule.Raw)
		r.load(m)
		m.notifyf("rule deleted")
		return nil
	}
	return nil
}

func (r *rulesScreen) selectedRule() *allowlist.Rule {
	idx := r.table.Cursor
	if idx < 0 || idx >= len(r.rowBound) {
		return nil
	}
	bi := r.rowBound[idx]
	if bi < 0 || bi >= len(r.bounds) {
		return nil
	}
	b := r.bounds[bi]
	// find which member corresponds to the cursor row within an expanded bound
	// by scanning the rendered order — approximate: return the member matching
	// the cursor by re-walking. For simplicity, if collapsed return superset.
	if !r.expanded[b.ID()] {
		return &r.bounds[bi].Superset
	}
	// walk rendered rows to find the member index for this cursor
	memberIdx := r.memberIndexAtCursor(idx, bi)
	if memberIdx >= 0 && memberIdx < len(r.bounds[bi].Members) {
		return &r.bounds[bi].Members[memberIdx]
	}
	return &r.bounds[bi].Superset
}

func (r *rulesScreen) memberIndexAtCursor(cursor, bi int) int {
	// Recompute the rendered order up to `cursor` and count members of bound bi.
	count := 0
	for i := 0; i < len(r.rowBound) && i <= cursor; i++ {
		if r.rowBound[i] != bi {
			continue
		}
		if r.rowBound[i] == bi && i == cursor {
			return count
		}
		count++
	}
	return -1
}

func splitRaw(raw string) (entry, ports string) {
	if i := strings.Index(raw, ":"); i >= 0 {
		return raw[:i], raw[i+1:]
	}
	return raw, ""
}

// ---- global rules ----

type globalScreen struct {
	table   *Table
	rules   []allowlist.Rule
	sortCol string
	sortRev bool
}

func newGlobalScreen(m *Model) *globalScreen {
	g := &globalScreen{
		table: NewTable([]tableCol{
			{Key: "ENTRY", Title: "ENTRY", Base: 28, Weight: 2},
			{Key: "PORTS", Title: "PORTS", Base: 12, Fixed: true},
			{Key: "FILE", Title: "FILE", Base: 20, Weight: 1},
		}),
		sortCol: "ENTRY",
	}
	g.table.Sortable = true
	g.table.SortCol = "ENTRY"
	return g
}

func (g *globalScreen) refresh(m *Model) {
	if !m.hasEnv {
		return
	}
	g.rules = allowlist.LoadBaseline(m.env)
	g.render(m)
}

func (g *globalScreen) rowColor(r *allowlist.Rule) lipglossColor {
	if strings.HasPrefix(r.Host, "@") {
		return cOrange
	}
	if r.Kind == "ip" {
		return cPurple
	}
	return cCyan
}

func (g *globalScreen) render(m *Model) {
	col, rev := g.sortCol, g.sortRev
	ew := g.table.ColWidth("ENTRY")
	fw := g.table.ColWidth("FILE")
	domains := filterRules(g.rules, func(r *allowlist.Rule) bool { return r.Kind == "domain" })
	ips := filterRules(g.rules, func(r *allowlist.Rule) bool { return r.Kind != "domain" })
	ordered := append(sortRulesCopy(domains, col, rev), sortRulesCopy(ips, col, rev)...)
	g.table.SortCol = col
	g.table.SortRev = rev
	var rows []tableRow
	for i := range ordered {
		r := ordered[i]
		c := g.rowColor(&r)
		entry := colorLines(wrapCell(r.Host, ew), c)
		fileCell := wrapCell(allowlist.FileFor(&r), fw)
		ports := r.Ports
		if ports == "" {
			ports = "-"
		}
		ports = fg(ports, c)
		height := max(lineCount(entry), lineCount(fileCell), 1)
		rows = append(rows, tableRow{Cells: []string{entry, ports, fileCell}, Height: height})
	}
	g.table.SetRows(rows)
}

func (g *globalScreen) View(w, h int) string {
	if len(g.rules) == 0 {
		return lipglossNewStyle().Padding(0, 1).Render("No baseline rules. Press a to add.")
	}
	return lipglossTitle("Network Rules (Global)") + "\n" + g.table.Render(w, h-1)
}

func (g *globalScreen) sortBy(key string) {
	if key != "ENTRY" && key != "PORTS" && key != "FILE" {
		return
	}
	if g.sortCol == key {
		g.sortRev = !g.sortRev
	} else {
		g.sortCol = key
		g.sortRev = false
	}
}

func (g *globalScreen) action(m *Model, key string) tea.Cmd {
	switch key {
	case "a":
		m.pushOverlay(newGlobalRuleFormOverlay(false, "domain", "", "", "", func(kind, full, cat string) tea.Cmd {
			if err := allowlist.AddBaseline(m.env, cat, kind, full); err != nil {
				m.notifyf("%v", err)
				return nil
			}
			g.refresh(m)
			m.notifyf("baseline rule added")
			return nil
		}))
		return nil
	case "e":
		r := g.selectedRule()
		if r == nil {
			return nil
		}
		old := r.Raw
		entry, ports := splitRaw(r.Raw)
		kind := r.Kind
		cat := r.Category
		m.pushOverlay(newGlobalRuleFormOverlay(true, kind, entry, ports, cat, func(k, full, newCat string) tea.Cmd {
			if err := allowlist.EditBaseline(m.env, k, old, full, cat, newCat); err != nil {
				m.notifyf("%v", err)
				return nil
			}
			g.refresh(m)
			m.notifyf("baseline rule updated")
			return nil
		}))
		return nil
	case "d":
		r := g.selectedRule()
		if r == nil {
			return nil
		}
		if err := allowlist.DeleteBaseline(m.env, r.Kind, r.Category, r.Raw); err != nil {
			m.notifyf("%v", err)
			return nil
		}
		g.refresh(m)
		m.notifyf("baseline rule deleted")
		return nil
	}
	return nil
}

func (g *globalScreen) selectedRule() *allowlist.Rule {
	idx := g.table.Cursor
	if idx < 0 || idx >= len(g.rules) {
		return nil
	}
	// rules are reordered in render; recompute by mirroring render order
	col, rev := g.sortCol, g.sortRev
	domains := filterRules(g.rules, func(r *allowlist.Rule) bool { return r.Kind == "domain" })
	ips := filterRules(g.rules, func(r *allowlist.Rule) bool { return r.Kind != "domain" })
	ordered := append(sortRulesCopy(domains, col, rev), sortRulesCopy(ips, col, rev)...)
	if idx < len(ordered) {
		return &ordered[idx]
	}
	return nil
}

// ---- build & images ----

type buildScreen struct {
	table *Table
	rows  []images.Row
}

func newBuildScreen(m *Model) *buildScreen {
	return &buildScreen{table: NewTable([]tableCol{
		{Key: "IMAGE", Title: "IMAGE", Base: 42, Weight: 1},
		{Key: "STATE", Title: "STATE", Base: 8, Fixed: true},
		{Key: "SIZE", Title: "SIZE", Base: 10, Fixed: true},
		{Key: "BUILT", Title: "BUILT", Base: 14, Fixed: true},
		{Key: "SECTION", Title: "SECTION", Base: 10, Fixed: true},
	})}
}

func (b *buildScreen) refresh(m *Model) {
	if !m.hasEnv {
		return
	}
	b.rows = images.Inventory(m.env)
	var rows []tableRow
	for _, r := range b.rows {
		state := fg("stale", cRed)
		if r.State == "current" {
			state = fg("current", cGreen)
		} else if r.State == "missing" {
			state = fg("missing", cRed)
		}
		size := r.Size
		if size == "" {
			size = "-"
		}
		built := r.Built
		rows = append(rows, tableRow{Cells: []string{r.Name, state, size, built, r.Section}, Height: 1})
	}
	b.table.SetRows(rows)
}

func (b *buildScreen) View(w, h int) string {
	return lipglossTitle("Build & Images") + "\n" + b.table.Render(w, h-1)
}

func (b *buildScreen) selected() *images.Row {
	idx := b.table.Cursor
	if idx < 0 || idx >= len(b.rows) {
		return nil
	}
	return &b.rows[idx]
}

func (b *buildScreen) action(m *Model, key string) tea.Cmd {
	switch key {
	case "b", "r":
		row := b.selected()
		if row == nil {
			m.notifyf("no image selected")
			return nil
		}
		rebuild := key == "r"
		ref := row.Name
		affected := images.CascadeAffected(m.env, ref)
		run := func() tea.Cmd {
			argv := images.BuildArgv(m.env, ref, rebuild)
			if argv == nil {
				m.notifyf("no build command for this image")
				return nil
			}
			o, cmd := newBuildLogOverlayRaw(argv, ref)
			m.pushOverlay(o)
			return cmd
		}
		if len(affected) > 0 {
			m.pushOverlay(&confirmOverlay{
				title: fmt.Sprintf("confirm %s - %s", map[bool]string{true: "rebuild", false: "build"}[rebuild], ref),
				body:  "Affects:\n  - " + strings.Join(affected, "\n  - "),
				onYes: run,
			})
			return nil
		}
		return run()
	case "R":
		var stale []string
		for _, r := range b.rows {
			if r.State == "stale" {
				stale = append(stale, r.Name)
			}
		}
		if len(stale) == 0 {
			m.notifyf("no stale images")
			return nil
		}
		m.pushOverlay(&confirmOverlay{
			title: "rebuild all stale",
			body:  "Will rebuild, in order:\n  - " + strings.Join(stale, "\n  - "),
			onYes: func() tea.Cmd {
				var jobs [][]string
				for _, ref := range stale {
					if argv := images.BuildArgv(m.env, ref, true); argv != nil {
						jobs = append(jobs, argv)
					}
				}
				if len(jobs) == 0 {
					m.notifyf("no rebuildable stale images")
					return nil
				}
				o, cmd := newBuildLogOverlayJobs(jobs, "REBUILD ALL STALE")
				m.pushOverlay(o)
				return cmd
			},
		})
		return nil
	case "l":
		m.notifyf("run a build (b/r/R) to open the log")
		return nil
	}
	return nil
}

// ---- mounts ----

type mountsScreen struct {
	table      *Table
	profileID  string
	needle     string
	lastMounts []mounts.Mount
}

func newMountsScreen(m *Model) *mountsScreen {
	return &mountsScreen{table: NewTable([]tableCol{
		{Key: "CONTAINER PATH", Title: "CONTAINER PATH", Base: 32, Weight: 1},
		{Key: "HOST SOURCE", Title: "HOST SOURCE", Base: 34, Weight: 1},
		{Key: "MODE", Title: "MODE", Base: 4, Fixed: true},
		{Key: "TYPE", Title: "TYPE", Base: 5, Fixed: true},
		{Key: "PERSIST", Title: "PERSIST", Base: 7, Fixed: true},
	})}
}

func (m *mountsScreen) setProfile(model *Model, pid string) {
	if pid == m.profileID {
		return
	}
	m.profileID = pid
	m.refresh(model)
}

func (m *mountsScreen) refresh(model *Model) {
	cw := m.table.ColWidth("CONTAINER PATH")
	hw := m.table.ColWidth("HOST SOURCE")
	var rows []tableRow
	var prof *state.Profile
	for _, p := range state.Load() {
		if p.ID == m.profileID {
			prof = &p
			break
		}
	}
	if prof != nil {
		ms := mounts.For(*prof)
		m.lastMounts = ms
		for _, mt := range ms {
			if m.needle != "" {
				joined := strings.ToLower(mt.Container + " " + mt.Host)
				if !strings.Contains(joined, m.needle) {
					continue
				}
			}
			persist := ""
			if mt.Persist {
				persist = "*"
			}
			cont := wrapCell(mt.Container, cw)
			host := wrapCell(mt.Host, hw)
			height := max(lineCount(cont), lineCount(host), 1)
			rows = append(rows, tableRow{Cells: []string{cont, host, mt.Mode, mt.Type, persist}, Height: height})
		}
	}
	m.table.SetRows(rows)
}

func (m *mountsScreen) View(w, h int) string {
	return m.table.Render(w, h)
}

// ---- shared helpers ----

func lineCount(s string) int {
	if s == "" {
		return 1
	}
	return strings.Count(s, "\n") + 1
}

func colorLines(text string, c lipglossColor) string {
	var out []string
	for _, ln := range strings.Split(text, "\n") {
		out = append(out, fg(ln, c))
	}
	return strings.Join(out, "\n")
}

// colorLinesKeepBold colours each line cyan but preserves an existing bold
// segment (the highlighted common suffix) by splitting on the bold escape.
// Simplest faithful approach: wrap each line in cyan; the bold suffix rendered
// by wrapHost is already a styled substring — re-styling cyan around it keeps
// the bold visible because lipgloss nested styles compose.
func colorLinesKeepBold(text string, c lipglossColor) string {
	return colorLines(text, c)
}

func filterRules(rules []allowlist.Rule, pred func(*allowlist.Rule) bool) []allowlist.Rule {
	var out []allowlist.Rule
	for i := range rules {
		if pred(&rules[i]) {
			out = append(out, rules[i])
		}
	}
	return out
}

func sortRulesCopy(rules []allowlist.Rule, col string, rev bool) []allowlist.Rule {
	out := append([]allowlist.Rule(nil), rules...)
	sortRules(out, func(r *allowlist.Rule) string {
		return strings.ToLower(colValue(r, col))
	}, rev)
	return out
}

// indexOfBound finds the index in `bounds` of the bound with the given id.
func indexOfBound(bounds []allowlist.Bound, id string) int {
	for i := range bounds {
		if bounds[i].ID() == id {
			return i
		}
	}
	return 0
}
