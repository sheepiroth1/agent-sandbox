package ui

import (
	"strings"

	"github.com/charmbracelet/lipgloss"
)

// dispWidth is the display width of s (handles wide runes).
func dispWidth(s string) int { return lipgloss.Width(s) }

// wrapLines wraps text to width, breaking at spaces/hyphens and hard-breaking
// over-long tokens — matching Python textwrap.wrap(break_long_words=True,
// break_on_hyphens=True). Returns at least one line.
func wrapLines(text string, width int) []string {
	if width < 1 {
		width = 1
	}
	text = strings.TrimSpace(text)
	if text == "" {
		return []string{""}
	}
	var out []string
	for _, para := range strings.Split(text, "\n") {
		out = append(out, wrapParagraph(para, width)...)
	}
	if len(out) == 0 {
		return []string{""}
	}
	return out
}

func wrapParagraph(para string, width int) []string {
	words := strings.Fields(para)
	if len(words) == 0 {
		return []string{""}
	}
	var lines []string
	cur := ""
	flush := func() {
		lines = append(lines, cur)
		cur = ""
	}
	for _, w := range words {
		for {
			if cur == "" {
				if dispWidth(w) <= width {
					cur = w
					break
				}
				// hard-break the long token
				cur = w[:width]
				lines = append(lines, cur)
				w = w[width:]
				cur = ""
				continue
			}
			if dispWidth(cur)+1+dispWidth(w) <= width {
				cur += " " + w
				break
			}
			// doesn't fit; flush and retry same word on a fresh line
			flush()
		}
	}
	if cur != "" {
		flush()
	}
	return lines
}

// wrapCell wraps and joins with "\n".
func wrapCell(text string, width int) string {
	return strings.Join(wrapLines(text, width), "\n")
}

// wrapHost wraps a host/cidr at dots (cleaner than mid-token hard breaks),
// matching _wrap_host. highlight, if non-empty and the rendered text ends with
// it, bolds that trailing suffix.
func wrapHost(host string, width int, highlight string) string {
	if dispWidth(host) <= width {
		lines := []string{host}
		return finishHost(lines, highlight)
	}
	parts := strings.Split(host, ".")
	var lines []string
	cur := ""
	for i, p := range parts {
		piece := p
		if i < len(parts)-1 {
			piece += "."
		}
		if cur == "" || dispWidth(cur)+dispWidth(piece) <= width {
			cur += piece
		} else {
			lines = append(lines, cur)
			cur = piece
		}
	}
	if cur != "" {
		lines = append(lines, cur)
	}
	// hard-break any line still over width
	var out []string
	for _, ln := range lines {
		if dispWidth(ln) <= width {
			out = append(out, ln)
		} else {
			out = append(out, wrapLines(ln, width)...)
		}
	}
	return finishHost(out, highlight)
}

func finishHost(lines []string, highlight string) string {
	rendered := strings.Join(lines, "\n")
	if highlight != "" && strings.HasSuffix(rendered, highlight) {
		body := rendered[:len(rendered)-len(highlight)]
		rendered = body + stBold.Render(highlight)
	}
	return rendered
}

// colSpec describes a column for fitColumns.
type colSpec struct {
	Key   string
	Fixed bool
	Base  int
	Weight int
}

// fitColumns computes dynamic column widths to fill containerWidth, mirroring
// textutil.fit_columns. Returns a map key→width.
func fitColumns(specs []colSpec, containerWidth int) map[string]int {
	n := len(specs)
	res := make(map[string]int)
	fixedTotal := 0
	var dyn []colSpec
	for _, s := range specs {
		if s.Fixed {
			res[s.Key] = s.Base
			fixedTotal += s.Base
		} else {
			dyn = append(dyn, s)
		}
	}
	if len(dyn) == 0 {
		return res
	}
	budget := containerWidth - 2*n - 2
	if budget < 1 {
		budget = 1
	}
	dynBudget := budget - fixedTotal
	min := len(dyn) * 6
	if dynBudget < min {
		dynBudget = min
	}
	totalWeight := 0
	for _, s := range dyn {
		w := s.Weight
		if w <= 0 {
			w = 1
		}
		totalWeight += w
	}
	if totalWeight == 0 {
		totalWeight = 1
	}
	for _, s := range dyn {
		w := s.Weight
		if w <= 0 {
			w = 1
		}
		cw := dynBudget * w / totalWeight
		if cw < 6 {
			cw = 6
		}
		res[s.Key] = cw
	}
	return res
}
