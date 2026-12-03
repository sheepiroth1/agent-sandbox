package ui

import (
	"strings"

	"github.com/charmbracelet/bubbletea"
	"github.com/charmbracelet/lipgloss"
)

// tableCol describes one column.
type tableCol struct {
	Key    string
	Title  string
	Base   int
	Fixed  bool
	Weight int
}

// tableRow is one rendered row: pre-styled/wrapped cell strings + its height.
type tableRow struct {
	Cells  []string
	Height int
	Tag    string // opaque id for the screen (e.g. bound index)
}

// Table is a generic data-table widget: cursor + scroll offset (preserved across
// re-renders, so expand/sort never resets the viewport), multi-line wrapped rows,
// and header-click sort via mouse.
type Table struct {
	Cols     []tableCol
	Rows     []tableRow
	Cursor   int
	Scroll   int
	SortCol  string
	SortRev  bool
	Sortable bool
	widths   map[string]int
	hasWidth bool
	// originX/originY are the screen coordinates of the table's top-left
	// (header) cell, set by the app before Render so mouse clicks can map to
	// columns. colRanges records each column's absolute x-range during Render.
	originX   int
	originY   int
	colRanges [][2]int
}

func NewTable(cols []tableCol) *Table {
	t := &Table{Cols: cols, widths: map[string]int{}}
	for _, c := range cols {
		t.widths[c.Key] = c.Base
	}
	return t
}

// SetOrigin sets the table's screen-space origin (used for header-click sort).
func (t *Table) SetOrigin(x, y int) { t.originX, t.originY = x, y }

func (t *Table) ColWidth(key string) int {
	if w, ok := t.widths[key]; ok {
		return w
	}
	return 20
}

func (t *Table) SetWidth(w int) {
	t.widths = fitColumns(colsToSpecs(t.Cols), w)
	t.hasWidth = true
}

func colsToSpecs(cols []tableCol) []colSpec {
	out := make([]colSpec, len(cols))
	for i, c := range cols {
		out[i] = colSpec{Key: c.Key, Fixed: c.Fixed, Base: c.Base, Weight: c.Weight}
	}
	return out
}

// SetRows replaces rows, preserving Cursor (clamped) and Scroll.
func (t *Table) SetRows(rows []tableRow) {
	t.Rows = rows
	if t.Cursor >= len(rows) {
		t.Cursor = len(rows) - 1
	}
	if t.Cursor < 0 {
		t.Cursor = 0
	}
	t.clampScroll()
}

// clampScroll keeps the cursor visible.
func (t *Table) clampScroll() {
	if len(t.Rows) == 0 {
		t.Scroll = 0
		return
	}
	curTop := 0
	for i := 0; i < t.Cursor && i < len(t.Rows); i++ {
		curTop += t.Rows[i].Height
	}
	// visible window = [Scroll, Scroll+viewH); clamp later in Render against viewH.
	if curTop < t.Scroll {
		t.Scroll = curTop
	}
}

// ensureVisible scrolls so the cursor is within the view of height viewH.
func (t *Table) ensureVisible(viewH int) {
	if len(t.Rows) == 0 || viewH <= 0 {
		return
	}
	curTop := 0
	for i := 0; i < t.Cursor && i < len(t.Rows); i++ {
		curTop += t.Rows[i].Height
	}
	curBottom := curTop + t.Rows[t.Cursor].Height
	if curTop < t.Scroll {
		t.Scroll = curTop
	} else if curBottom > t.Scroll+viewH {
		t.Scroll = curBottom - viewH
		if t.Scroll < 0 {
			t.Scroll = 0
		}
	}
}

// Move the cursor by delta rows (clamped); scroll to keep visible.
func (t *Table) Move(delta int, viewH int) {
	if len(t.Rows) == 0 {
		return
	}
	// step row by row so multi-line heights are respected
	if delta > 0 {
		for i := 0; i < delta && t.Cursor < len(t.Rows)-1; i++ {
			t.Cursor++
		}
	} else if delta < 0 {
		for i := 0; i < -delta && t.Cursor > 0; i++ {
			t.Cursor--
		}
	}
	t.ensureVisible(viewH)
}

// Page moves by viewH rows.
func (t *Table) Page(delta int, viewH int) {
	if len(t.Rows) == 0 || viewH <= 0 {
		return
	}
	// approximate: count rows whose top falls within the page
	consumed := 0
	if delta > 0 {
		for i := t.Cursor; i < len(t.Rows); i++ {
			if consumed >= viewH {
				break
			}
			t.Cursor = i
			consumed += t.Rows[i].Height
		}
		if t.Cursor < len(t.Rows)-1 {
			t.Cursor++
		}
	} else {
		consumed = 0
		for i := t.Cursor; i >= 0; i-- {
			if consumed >= viewH {
				break
			}
			t.Cursor = i
			consumed += t.Rows[i].Height
		}
		if t.Cursor > 0 {
			t.Cursor--
		}
	}
	t.ensureVisible(viewH)
}

// atTop reports whether the cursor is on the first row (or empty).
func (t *Table) atTop() bool { return t.Cursor <= 0 || len(t.Rows) == 0 }

// atBottom reports whether the cursor is on the last row (or empty).
func (t *Table) atBottom() bool {
	return len(t.Rows) == 0 || t.Cursor >= len(t.Rows)-1
}

// ensureCursor places the cursor on the first data row if it's out of range.
func (t *Table) ensureCursor() {
	if len(t.Rows) == 0 {
		t.Cursor = 0
		return
	}
	if t.Cursor < 0 || t.Cursor >= len(t.Rows) {
		t.Cursor = 0
	}
}

// ClickSort reports the column key hit by a mouse click at absolute screen
// coords (x, y), using the origin/colRanges recorded during the last Render.
// Returns "" if the click isn't on the header row.
func (t *Table) ClickSort(x, y int) string {
	if y != t.originY {
		return ""
	}
	for i, r := range t.colRanges {
		if x >= r[0] && x < r[1] {
			return t.Cols[i].Key
		}
	}
	return ""
}

var (
	tHeaderStyle = lipgloss.NewStyle().Bold(true).Foreground(cWhite)
	cursorStyle  = lipgloss.NewStyle().Reverse(true)
)

// Render draws the header + the visible rows into a box of (width, height).
func (t *Table) Render(width, height int) string {
	if height < 1 {
		height = 1
	}
	if !t.hasWidth {
		t.SetWidth(width)
	}
	// Header — cells joined with the same 2-space gap the rows use, so column
	// x-positions line up for mouse clicks.
	headerCells := make([]string, len(t.Cols))
	t.colRanges = make([][2]int, len(t.Cols))
	cx := t.originX
	for i, c := range t.Cols {
		w := t.ColWidth(c.Key)
		title := c.Title
		if t.Sortable && t.SortCol == c.Key {
			if t.SortRev {
				title += " ▼"
			} else {
				title += " ▲"
			}
		}
		headerCells[i] = padTrunc(title, w)
		t.colRanges[i] = [2]int{cx, cx + w + 2} // include the inter-col gap
		cx += w + 2
	}
	header := strings.Join(headerCells, "  ")
	headerLine := tHeaderStyle.Render(header)

	// Rows
	viewH := height - 1
	t.ensureVisible(viewH)
	var rendered []string
	rendered = append(rendered, headerLine)

	// accumulate from Scroll offset
	curTop := 0
	startIdx := 0
	for i, r := range t.Rows {
		if curTop >= t.Scroll {
			startIdx = i
			break
		}
		curTop += r.Height
		startIdx = i + 1
	}
	_ = curTop

	used := 0
	for i := startIdx; i < len(t.Rows) && used < viewH; i++ {
		r := t.Rows[i]
		isCur := i == t.Cursor
		cellLines := make([][]string, len(t.Cols))
		maxLines := 1
		for ci, c := range t.Cols {
			w := t.ColWidth(c.Key)
			lines := strings.Split(r.Cells[ci], "\n")
			for j := range lines {
				lines[j] = padTrunc(lines[j], w)
			}
			if len(lines) > maxLines {
				maxLines = len(lines)
			}
			cellLines[ci] = lines
		}
		for ln := 0; ln < maxLines && used < viewH; ln++ {
			parts := make([]string, len(t.Cols))
			for ci := range t.Cols {
				s := ""
				if ln < len(cellLines[ci]) {
					s = cellLines[ci][ln]
				} else {
					s = strings.Repeat(" ", t.ColWidth(t.Cols[ci].Key))
				}
				parts[ci] = s
			}
			line := strings.Join(parts, "  ") // 2-space gap between columns
			if isCur {
				line = cursorStyle.Render(line)
			}
			rendered = append(rendered, line)
			used++
		}
	}
	// fill blanks
	for used < viewH {
		rendered = append(rendered, "")
		used++
	}
	return strings.Join(rendered, "\n")
}

// padTrunc pads s with trailing spaces to width, or truncates (by display width).
func padTrunc(s string, width int) string {
	dw := dispWidth(s)
	if dw > width {
		// truncate rune-by-rune
		out := ""
		for _, r := range s {
			if dispWidth(out+string(r)) > width {
				break
			}
			out += string(r)
		}
		return out
	}
	return s + strings.Repeat(" ", width-dw)
}

// (tea import kept for mouse support used by callers)
var _ tea.Msg
