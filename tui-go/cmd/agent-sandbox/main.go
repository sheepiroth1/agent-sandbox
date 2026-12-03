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
	// Loop so the create-sandbox handover can run in the foreground and then
	// the TUI relaunches — the same contract the Python console-script wrapper
	// provides (exit 42 → run handover.sh → relaunch).
	for {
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
		if exitCode == state.HandoverExitCode && state.HandoverExists() {
			// The model wrote handover.sh (cd '<project>' && exec
			// agent_sandbox_start.py …); run it in the foreground with the tty,
			// then relaunch the TUI.
			if err := state.RunHandover(); err != nil {
				fmt.Fprintf(os.Stderr, "agent-sandbox: handover failed: %v\n", err)
			}
			state.ClearHandover()
			continue
		}
		os.Exit(exitCode)
	}
}
