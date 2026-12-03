// Package mirrors tui/controllers/mounts.py via the Python bridge (which uses
// agent_sandbox_start's constants, keeping the mount table consistent with the
// launcher).
package mounts

import (
	"encoding/json"
	"fmt"

	"agent-sandbox-tui/internal/bridge"
	"agent-sandbox-tui/internal/state"
)

// Mount mirrors controllers/mounts.Mount.
type Mount struct {
	Container string `json:"container"`
	Host      string `json:"host"`
	Mode      string `json:"mode"`
	Type      string `json:"type"`
	Persist   bool   `json:"persist"`
}

// For returns the mount table for a profile.
func For(prof state.Profile) []Mount {
	pj, _ := json.Marshal(map[string]interface{}{
		"harness":       prof.Harness,
		"id":            prof.ID,
		"project_path":  prof.ProjectPath,
		"project_name":  prof.ProjectName,
		"flags":         prof.Flags,
	})
	out, err := bridge.MountsJSON(string(pj))
	if err != nil {
		return nil
	}
	var m []Mount
	if err := json.Unmarshal(out, &m); err != nil {
		return nil
	}
	return m
}

var _ = fmt.Sprintf
