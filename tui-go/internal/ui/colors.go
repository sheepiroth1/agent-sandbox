// Package ui is the Bubble Tea + lipgloss front end for the agent-sandbox TUI.
// It mirrors the layout, navigation, and interactions documented in
// tui-design/tui-design-implemented.md.
package ui

import "github.com/charmbracelet/lipgloss"

// lipglossColor is an alias so screen code can name the colour type concisely.
type lipglossColor = lipgloss.Color

// Color presets (match tui-design-implemented.md §25).
var (
	cGreen   = lipgloss.Color("#00d700")
	cYellow  = lipgloss.Color("#d7d700")
	cRed     = lipgloss.Color("#d70000")
	cCyan    = lipgloss.Color("#00d7d7")
	cPurple  = lipgloss.Color("#af87ff") // medium_purple1
	cOrange  = lipgloss.Color("#ff8700") // orange1
	cGrey    = lipgloss.Color("#808080")
	cDim     = lipgloss.Color("#6a6a6a")
	cWhite   = lipgloss.Color("#e4e4e4")
)

// fg styles a string with a foreground colour.
func fg(s string, c lipgloss.Color) string {
	return lipgloss.NewStyle().Foreground(c).Render(s)
}

// styled is a cached helper for frequently-used coloured renders.
var (
	stRunning = lipgloss.NewStyle().Foreground(cGreen)
	stStopped = lipgloss.NewStyle().Foreground(cRed)
	stCreate  = lipgloss.NewStyle().Foreground(cYellow)
	stDim     = lipgloss.NewStyle().Foreground(cDim)
	stBold    = lipgloss.NewStyle().Bold(true)
)
