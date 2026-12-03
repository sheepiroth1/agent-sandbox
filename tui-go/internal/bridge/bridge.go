// Package bridge calls the repo's shared Python helper_scripts (merge_allowlist,
// project_image) so the Go TUI and the egress gateway never drift. The Python
// script is embedded; the repo root (dir containing paths.env) is located at
// runtime and passed to it so it can import helper_scripts.
package bridge

import (
	_ "embed"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"

	"agent-sandbox-tui/internal/paths"
)

//go:embed bridge.py
var bridgePy string

// pythonExe picks a Python interpreter: $ASB_PYTHON, then the Python TUI's
// venv (which has the pinned idna/validators matching the gateway image), then
// python3 on PATH.
func pythonExe() string {
	if p := os.Getenv("ASB_PYTHON"); p != "" {
		if _, err := os.Stat(p); err == nil {
			return p
		}
	}
	if repo := paths.RepoRoot(); repo != "" {
		venv := filepath.Join(repo, "tui", ".venv", "bin", "python")
		if _, err := os.Stat(venv); err == nil {
			return venv
		}
	}
	if p, err := exec.LookPath("python3"); err == nil {
		return p
	}
	return "python3"
}

// run writes bridge.py to a temp file and invokes it with the repo root + args.
func run(args ...string) ([]byte, error) {
	repo := paths.RepoRoot()
	if repo == "" {
		return nil, fmt.Errorf("cannot locate repo root (dir containing paths.env)")
	}
	f, err := os.CreateTemp("", "asb-bridge-*.py")
	if err != nil {
		return nil, err
	}
	if _, err := f.WriteString(bridgePy); err != nil {
		_ = f.Close()
		return nil, err
	}
	name := f.Name()
	_ = f.Close()
	defer os.Remove(name)

	cmd := exec.Command(pythonExe(), append([]string{name, repo}, args...)...)
	var stdout, stderr strings.Builder
	cmd.Stdout = &stdout
	cmd.Stderr = &stderr
	if err := cmd.Run(); err != nil {
		return nil, fmt.Errorf("bridge %s: %w; stderr: %s", args[0], err, stderr.String())
	}
	return []byte(stdout.String()), nil
}

// MergeJSON returns the raw JSON from merge_allowlist.load_rules_with_source +
// coverage_bounds for the given baseline/project dirs.
func MergeJSON(baselineDir, projectDir, projectID string) ([]byte, error) {
	return run("merge", baselineDir, projectDir, projectID)
}

// ProjectIdentity calls project_image.project_identity → (name, id).
func ProjectIdentity(projectDir string) (name, id string, err error) {
	out, err := run("project_identity", projectDir)
	if err != nil {
		return "", "", err
	}
	var res struct {
		Name string `json:"name"`
		ID   string `json:"id"`
	}
	if err := json.Unmarshal(out, &res); err != nil {
		return "", "", fmt.Errorf("parse project_identity: %w", err)
	}
	return res.Name, res.ID, nil
}

// MountsJSON returns the raw JSON mount table for a profile (JSON-encoded).
func MountsJSON(profileJSON string) ([]byte, error) {
	return run("mounts", profileJSON)
}
