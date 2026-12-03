// Package state manages the sandbox profile cache (~/.config/agent-sandbox/
// sandboxes.json) and the start/exec handover file, mirroring tui/state.py.
package state

import (
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"

	"agent-sandbox-tui/internal/paths"
	"agent-sandbox-tui/internal/project"
	"agent-sandbox-tui/internal/shquote"
)

// HandoverExitCode is returned by main when a handover.sh was written, so the
// outer wrapper runs it in the foreground then relaunches the TUI.
const HandoverExitCode = 42

func configDir() string {
	if x := os.Getenv("XDG_CONFIG_HOME"); x != "" {
		return filepath.Join(x, "agent-sandbox")
	}
	home, _ := os.UserHomeDir()
	return filepath.Join(home, ".config", "agent-sandbox")
}
func cacheFile() string  { return filepath.Join(configDir(), "sandboxes.json") }
func handoverFile() string { return filepath.Join(configDir(), "handover.sh") }

// Flags are the per-profile toggles.
type Flags struct {
	IPv6         bool `json:"ipv6"`
	BypassEgress bool `json:"bypass_egress"`
}

// Profile mirrors tui/state.Profile.
type Profile struct {
	ID          string `json:"id"`
	ProjectPath string `json:"project_path"`
	ProjectName string `json:"project_name"`
	Harness     string `json:"harness"`
	Flags       Flags  `json:"flags"`
	Created     string `json:"created"`
	LastStarted string `json:"last_started"`
	Notes       string `json:"notes"`
}

type cacheDoc struct {
	Version   int       `json:"version"`
	Sandboxes []Profile `json:"sandboxes"`
}

func ensureDir() { _ = os.MkdirAll(configDir(), 0o755) }

// Load reads the profile cache; empty list on missing/corrupt.
func Load() []Profile {
	b, err := os.ReadFile(cacheFile())
	if err != nil {
		return nil
	}
	var doc cacheDoc
	if err := json.Unmarshal(b, &doc); err != nil {
		return nil
	}
	return doc.Sandboxes
}

func save(profs []Profile) error {
	ensureDir()
	doc := cacheDoc{Version: 1, Sandboxes: profs}
	b, err := json.MarshalIndent(doc, "", "  ")
	if err != nil {
		return err
	}
	b = append(b, '\n')
	return os.WriteFile(cacheFile(), b, 0o644)
}

// Register creates or updates a profile for projectPath+harness. Mirrors
// state.register (uses project.Identity).
func Register(projectPath, harness string, flags Flags) Profile {
	name, id := project.Identity(projectPath)
	profs := Load()
	for i, p := range profs {
		if p.ID == id {
			profs[i].ProjectPath = projectPath
			profs[i].ProjectName = name
			profs[i].Harness = harness
			profs[i].Flags = flags
			_ = save(profs)
			return profs[i]
		}
	}
	p := Profile{
		ID:          id,
		ProjectPath: projectPath,
		ProjectName: name,
		Harness:     harness,
		Flags:       flags,
		Created:     time.Now().Format("2006-01-02T15:04:05Z07:00"),
	}
	profs = append(profs, p)
	_ = save(profs)
	return p
}

func UpdateLastStarted(id string) {
	profs := Load()
	for i, p := range profs {
		if p.ID == id {
			profs[i].LastStarted = time.Now().Format("2006-01-02T15:04:05Z07:00")
			_ = save(profs)
			return
		}
	}
}

func Remove(id string) {
	profs := Load()
	out := profs[:0]
	for _, p := range profs {
		if p.ID != id {
			out = append(out, p)
		}
	}
	_ = save(out)
}

// WriteHandover writes handover.sh: cd '<cwd>' && exec <argv...>, mode 0700.
func WriteHandover(argv []string, cwd string) error {
	ensureDir()
	parts := []string{fmt.Sprintf("cd %s", shquote.Quote(cwd)), "exec"}
	parts = append(parts, argv...)
	body := strings.Join(parts, " ") + "\n"
	return os.WriteFile(handoverFile(), []byte(body), 0o700)
}

// HandoverExists reports whether a handover.sh is present (main returns 42).
func HandoverExists() bool {
	if _, err := os.Stat(handoverFile()); err == nil {
		return true
	}
	return false
}

// RunHandover executes handover.sh in the foreground (tty connected) so the
// start script takes over the terminal. Mirrors the outer wrapper the Python
// console-script relies on. Returns the run error.
func RunHandover() error {
	p := handoverFile()
	if _, err := os.Stat(p); err != nil {
		return nil
	}
	cmd := exec.Command("sh", p)
	cmd.Stdin, cmd.Stdout, cmd.Stderr = os.Stdin, os.Stdout, os.Stderr
	return cmd.Run()
}

// ClearHandover removes the handover file (after it has run).
func ClearHandover() { _ = os.Remove(handoverFile()) }

// RepoRoot exposes the repo root (dir containing paths.env) for callers that
// need START_SCRIPT etc.
func RepoRoot() string { return paths.RepoRoot() }

// StartScript returns the agent_sandbox_start.py path.
func StartScript() string { return filepath.Join(RepoRoot(), "agent_sandbox_start.py") }

// InsideSandboxDir mirrors agent_sandbox_start.inside_sandbox_dir: true if
// projectDir is AGENT_SANDBOX_ROOT or inside it.
func InsideSandboxDir(projectDir string, env paths.Env) bool {
	root, err := filepath.Abs(env["AGENT_SANDBOX_ROOT"])
	if err != nil {
		return false
	}
	abs, err := filepath.Abs(projectDir)
	if err != nil {
		return false
	}
	if abs == root {
		return true
	}
	// is root an ancestor of abs?
	rel, err := filepath.Rel(root, abs)
	if err != nil {
		return false
	}
	return rel != ".." && !strings.HasPrefix(rel, ".."+string(filepath.Separator))
}

