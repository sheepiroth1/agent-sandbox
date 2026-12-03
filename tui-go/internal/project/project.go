// Package project exposes project_image.project_identity via the Python bridge,
// keeping identity derivation consistent with the rest of the repo.
package project

import "agent-sandbox-tui/internal/bridge"

// Identity returns (name, id) for a project directory path, delegating to
// helper_scripts/project_image.py.
func Identity(projectDir string) (name, id string) {
	n, i, err := bridge.ProjectIdentity(projectDir)
	if err != nil {
		// Bridge unavailable — fall back to a faithful inline copy of
		// project_image.project_identity so registration still works.
		return fallback(projectDir)
	}
	return n, i
}

// fallback mirrors project_image.project_identity for offline use.
func fallback(projectDir string) (name, id string) {
	s := projectDir
	for len(s) > 0 && s[0] == '/' {
		s = s[1:]
	}
	out := make([]byte, 0, len(s))
	for _, r := range s {
		switch r {
		case '/', '\\', ':':
			out = append(out, '-')
		default:
			out = append(out, byte(r))
		}
	}
	name = string(out)
	id = "--" + name + "--"
	return
}
