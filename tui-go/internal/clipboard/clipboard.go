// Package clipboard copies text to the system clipboard, mirroring
// tui/clipboard.py. It tries (in order, whichever is on PATH): clip.exe (WSL),
// xclip, xsel, wl-copy, pbcopy.
package clipboard

import (
	"os/exec"
	"strings"
)

// Copy returns (ok, toolNameOrError). On success the text is on the clipboard.
func Copy(text string) (bool, string) {
	type cand struct {
		name string
		argv []string
	}
	var cands []cand
	if p, err := exec.LookPath("clip.exe"); err == nil {
		cands = append(cands, cand{"clip.exe", []string{p}})
	}
	if p, err := exec.LookPath("xclip"); err == nil {
		cands = append(cands, cand{"xclip", []string{p, "-selection", "clipboard"}})
	}
	if p, err := exec.LookPath("xsel"); err == nil {
		cands = append(cands, cand{"xsel", []string{p, "--clipboard", "--input"}})
	}
	if p, err := exec.LookPath("wl-copy"); err == nil {
		cands = append(cands, cand{"wl-copy", []string{p}})
	}
	if p, err := exec.LookPath("pbcopy"); err == nil {
		cands = append(cands, cand{"pbcopy", []string{p}})
	}
	for _, c := range cands {
		cmd := exec.Command(c.argv[0], c.argv[1:]...)
		cmd.Stdin = strings.NewReader(text)
		if err := cmd.Run(); err == nil {
			return true, c.name
		}
	}
	return false, "no clipboard tool found (install xclip / wl-copy, or use clip.exe on WSL)"
}
