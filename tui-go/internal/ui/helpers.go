package ui

import (
	"sort"
	"strings"

	"github.com/charmbracelet/lipgloss"

	"agent-sandbox-tui/internal/allowlist"
)

// sortRules sorts rules in place by keyfn, optionally reversed.
func sortRules(rules []allowlist.Rule, keyfn func(*allowlist.Rule) string, rev bool) {
	sort.SliceStable(rules, func(i, j int) bool {
		a, b := keyfn(&rules[i]), keyfn(&rules[j])
		if rev {
			return a > b
		}
		return a < b
	})
}

// sortBounds sorts bounds in place by keyfn over each bound, optionally reversed.
func sortBounds(bounds []allowlist.Bound, keyfn func(*allowlist.Bound) string, rev bool) {
	sort.SliceStable(bounds, func(i, j int) bool {
		a, b := keyfn(&bounds[i]), keyfn(&bounds[j])
		if rev {
			return a > b
		}
		return a < b
	})
}

// lipglossTitle renders a bold section title.
func lipglossTitle(s string) string {
	return lipgloss.NewStyle().Bold(true).Padding(0, 1).Render(s)
}

// lipglossNewStyle returns a fresh style (parity helper).
func lipglossNewStyle() lipgloss.Style { return lipgloss.NewStyle() }

// joinNonEmpty joins non-empty parts with sep.
func joinNonEmpty(parts []string, sep string) string {
	var out []string
	for _, p := range parts {
		if strings.TrimSpace(p) != "" {
			out = append(out, p)
		}
	}
	return strings.Join(out, sep)
}
