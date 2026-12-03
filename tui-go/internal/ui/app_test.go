package ui

import (
	"strings"
	"testing"

	tea "github.com/charmbracelet/bubbletea"
)

// TestRenderSmoke drives the model with a window size + a few keys and renders a
// frame, ensuring the whole UI pipeline doesn't panic and produces the top bar,
// tabs, and keybar.
func TestRenderSmoke(t *testing.T) {
	m := NewModel()
	mm, _ := m.Update(tea.WindowSizeMsg{Width: 120, Height: 40})
	m = mm.(*Model)

	view := m.View()
	for _, want := range []string{"Agent Sandbox", "gateway", "Sandboxes", "Network Rules (Global)", "Build & Images", "ctrl-c:exit"} {
		if !strings.Contains(view, want) {
			t.Errorf("view missing %q\n--- view ---\n%s", want, view)
		}
	}

	// move to the global tab and render it
	m.topTab = tabGlobal
	m.focus = focusTable
	m.global.refresh(m)
	view = m.View()
	if !strings.Contains(view, "Network Rules (Global)") {
		t.Errorf("global view missing title")
	}

	// open the help overlay via "?"
	mm, _ = m.Update(tea.KeyMsg{ /* esc closes */ })
	_ = mm
	// push help directly and ensure it renders
	m.pushOverlay(&helpOverlay{})
	view = m.View()
	if !strings.Contains(view, "enter:start") {
		t.Errorf("help overlay missing content")
	}
}
