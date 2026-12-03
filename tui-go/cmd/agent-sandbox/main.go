// Command agent-sandbox is the Bubble Tea TUI for managing agent sandboxes,
// allowlists, and images — a Go port of the Python/Textual TUI under tui/.
package main

import (
	"fmt"
	"os"

	tea "github.com/charmbracelet/bubbletea"

	"agent-sandbox-tui/internal/ui"
)

func main() {
	p := tea.NewProgram(ui.NewModel(),
		tea.WithAltScreen(),
		tea.WithMouseCellMotion(),
	)
	if _, err := p.Run(); err != nil {
		fmt.Fprintf(os.Stderr, "agent-sandbox: %v\n", err)
		os.Exit(1)
	}
}
