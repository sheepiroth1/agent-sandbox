package ui

import (
	"strings"
	"testing"

	"agent-sandbox-tui/internal/allowlist"
)

// TestGlobalHeaderClickSort proves clicking a column header sorts the table and
// a second click toggles direction.
func TestGlobalHeaderClickSort(t *testing.T) {
	g := newGlobalScreen(nil)
	g.table.SetWidth(120)
	g.table.Sortable = true
	g.rules = []allowlist.Rule{
		{Source: "baseline", Kind: "domain", Host: "zebra.com", Ports: "443", Raw: "zebra.com:443"},
		{Source: "baseline", Kind: "domain", Host: "alpha.com", Ports: "443", Raw: "alpha.com:443"},
	}
	g.sortCol = "ENTRY"
	g.sortRev = false
	g.render(&Model{})

	// ENTRY is the first column; origin (0,3). Click within its x-range at y=3.
	g.table.SetOrigin(0, 3)
	g.table.Render(120, 10) // populate colRanges
	if got := g.table.ClickSort(5, 3); got != "ENTRY" {
		t.Fatalf("ClickSort(5,3)=%q want ENTRY", got)
	}
	// ascending → first row host is alpha
	if !strings.Contains(g.table.Rows[0].Cells[0], "alpha.com") {
		t.Fatalf("asc: first row = %q, want alpha.com", g.table.Rows[0].Cells[0])
	}
	// toggle to descending via sortBy
	g.sortBy("ENTRY")
	g.render(&Model{})
	if !strings.Contains(g.table.Rows[0].Cells[0], "zebra.com") {
		t.Fatalf("desc: first row = %q, want zebra.com", g.table.Rows[0].Cells[0])
	}
}

// TestRulesExpand proves space toggles a multi-bound between collapsed (1 row)
// and expanded (member rows), and that the view actually re-renders.
func TestRulesExpand(t *testing.T) {
	r := newRulesScreen(nil)
	r.table.SetWidth(120)
	docker := allowlist.Rule{Source: "baseline", Kind: "domain", Host: "*.docker.com", Ports: "443", Raw: "*.docker.com:443"}
	sub := allowlist.Rule{Source: "project", Kind: "domain", Host: "production.cloudflare.docker.com", Ports: "443", Raw: "production.cloudflare.docker.com:443"}
	r.bounds = []allowlist.Bound{{Members: []allowlist.Rule{docker, sub}, Superset: docker}}
	r.sortCol = "ENTRY"
	r.render(&Model{})

	if len(r.table.Rows) != 1 {
		t.Fatalf("collapsed: %d rows, want 1", len(r.table.Rows))
	}
	// place cursor on the bound's row and toggle with space
	r.table.Cursor = 0
	r.action(&Model{}, " ")
	if !r.expanded[r.bounds[0].ID()] {
		t.Fatal("space did not mark the bound expanded")
	}
	if len(r.table.Rows) != 2 {
		t.Fatalf("expanded: %d rows, want 2 (members)", len(r.table.Rows))
	}
	// collapse again
	r.action(&Model{}, " ")
	if r.expanded[r.bounds[0].ID()] {
		t.Fatal("space did not collapse the bound")
	}
	if len(r.table.Rows) != 1 {
		t.Fatalf("re-collapsed: %d rows, want 1", len(r.table.Rows))
	}
}
