// Package ui is the Bubble Tea + lipgloss front end for the agent-sandbox TUI.
// It mirrors the layout, navigation, and interactions documented in
// tui-design/tui-design-implemented.md.
package ui

import "github.com/charmbracelet/lipgloss"

// lipglossColor is an alias so screen code can name the colour type concisely.
type lipglossColor = lipgloss.Color

// Color presets — matched to Textual's named-colour RGB (textual
// _color_constants.py) so the Go port renders the same as the Python TUI:
// green=#008000, cyan=#00ffff, red=#ff0000, yellow=#ffff00, grey=#808080.
// medium_purple1=#af87ff and orange1=#ff8700 are the X11 values the Python TUI
// uses (already correct).
var (
	cGreen  = lipgloss.Color("#008000")
	cYellow = lipgloss.Color("#ffff00")
	cRed    = lipgloss.Color("#ff0000")
	cCyan   = lipgloss.Color("#00ffff")
	cPurple = lipgloss.Color("#af87ff") // medium_purple1
	cOrange = lipgloss.Color("#ff8700") // orange1
	cGrey   = lipgloss.Color("#808080")
	cDim    = lipgloss.Color("#808080")
	cWhite  = lipgloss.Color("#e4e4e4")
	cBlack  = lipgloss.Color("#000000")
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
