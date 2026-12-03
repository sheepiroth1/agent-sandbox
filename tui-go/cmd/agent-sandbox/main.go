// Command agent-sandbox is the Bubble Tea TUI for managing agent sandboxes,
// allowlists, and images — a Go port of the Python/Textual TUI under tui/.
package main

import (
	"fmt"
	"os"

	tea "github.com/charmbracelet/bubbletea"

	"agent-sandbox-tui/internal/state"
	"agent-sandbox-tui/internal/ui"
)

func main() {
	opts := []tea.ProgramOption{
		tea.WithAltScreen(),
		tea.WithMouseCellMotion(),
	}
	p := tea.NewProgram(ui.NewModel(), opts...)
	final, err := p.Run()
	if err != nil {
		fmt.Fprintf(os.Stderr, "agent-sandbox: %v\n", err)
		os.Exit(1)
	}
	exitCode := 0
	if m, ok := final.(*ui.Model); ok {
		exitCode = m.ExitCode()
	}
	// Create-sandbox handover: exit 42 so the outer wrapper runs handover.sh
	// (cd + exec agent_sandbox_start.py) in the foreground, then relaunches.
	if exitCode == state.HandoverExitCode || state.HandoverExists() {
		os.Exit(state.HandoverExitCode)
	}
	os.Exit(exitCode)
}
