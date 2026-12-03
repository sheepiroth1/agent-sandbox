// Package paths resolves the repo's paths.env into directory paths, mirroring
// tui/paths.py + agent_sandbox_start.load_paths_env.
//
// paths.env is a shell fragment (it uses ${HOME} and cross-references), so it
// is sourced via bash and the resulting environment is read back null-separated
// — exactly as the Python load_paths_env does. The file is embedded as a
// build-time fallback; a live paths.env found by walking up from the CWD or the
// executable is preferred so the binary stays current with the repo.
package paths

import (
	"bytes"
	_ "embed"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
)

//go:embed paths.env.embed
var embeddedEnv string

// Env is the parsed paths.env.
type Env map[string]string

func (e Env) Get(k string) string { return e[k] }

// findLive walks up from `start` looking for a directory containing paths.env.
func findLive(start string) string {
	dir := start
	for i := 0; i < 12; i++ {
		candidate := filepath.Join(dir, "paths.env")
		if b, err := os.ReadFile(candidate); err == nil && len(bytes.TrimSpace(b)) > 0 {
			return candidate
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			break
		}
		dir = parent
	}
	return ""
}

// LoadEnv sources paths.env (live if found, else embedded) and returns the env.
func LoadEnv() (Env, error) {
	src := ""
	if cwd, err := os.Getwd(); err == nil {
		src = findLive(cwd)
	}
	if src == "" {
		if exe, err := os.Executable(); err == nil {
			src = findLive(filepath.Dir(exe))
		}
	}

	var path string
	var cleanup func()
	if src != "" {
		path = src
	} else {
		// Write the embedded env to a temp file so bash can source it.
		f, err := os.CreateTemp("", "paths-*.env")
		if err != nil {
			return nil, fmt.Errorf("write embedded paths.env: %w", err)
		}
		_, _ = f.WriteString(embeddedEnv)
		_ = f.Close()
		path = f.Name()
		cleanup = func() { _ = os.Remove(path) }
	}
	if cleanup != nil {
		defer cleanup()
	}

	cmd := exec.Command("bash", "-c", `set -a; source "$1"; env -0`, "_", path)
	out, err := cmd.Output()
	if err != nil {
		return nil, fmt.Errorf("source paths.env: %w", err)
	}
	env := Env{}
	for _, entry := range bytes.Split(out, []byte{0}) {
		i := bytes.IndexByte(entry, '=')
		if i < 0 {
			continue
		}
		env[string(entry[:i])] = string(entry[i+1:])
	}
	return env, nil
}

// Resolved dirs from env keys.

func Root(e Env) string      { return e["AGENT_SANDBOX_ROOT"] }
func MountsDir(e Env) string { return e["PROJECT_MOUNTS_DIR"] }
func HarnessLayerDir(e Env) string { return e["HARNESS_LAYER_DIR"] }
func SingboxDir(e Env) string     { return e["SINGBOX_DIR"] }
func NetworkRulesDir(e Env) string { return e["NETWORK_RULES_DIR"] }
func GatewayDir(e Env) string     { return e["GATEWAY_DIR"] }
func ImageBuildDir(e Env) string  { return e["IMAGE_BUILD_DIR"] }
func ProjectLayerDir(e Env) string { return e["PROJECT_LAYER_DIR"] }

// BaselineDir = NetworkRulesDir/global_rules (baseline allowlist root).
func BaselineDir(e Env) string { return filepath.Join(NetworkRulesDir(e), "global_rules") }

// ProjectRulesDir = NetworkRulesDir/project_rules/<projectID>.
func ProjectRulesDir(e Env, projectID string) string {
	return filepath.Join(NetworkRulesDir(e), "project_rules", projectID)
}

// RepoRoot returns the repository root (dir containing paths.env), or "".
func RepoRoot() string {
	if cwd, err := os.Getwd(); err == nil {
		if live := findLive(cwd); live != "" {
			return filepath.Dir(live)
		}
	}
	return ""
}

// EnsureLeadingSlash is unused but kept for parity; returns s unchanged.
func EnsureLeadingSlash(s string) string { return strings.TrimPrefix(s, "") }
