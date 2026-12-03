// Package allowlist is the Go TUI's adapter over the shared Python
// merge_allowlist helper (via internal/bridge) plus the TUI-owned line
// write-back and presentation helpers (FileFor, OverlapFor, categories, CRUD).
//
// The bound-grouping truth comes from helper_scripts/merge_allowlist.py through
// the bridge so the TUI and the egress gateway never drift. FileFor/OverlapFor
// and the .conf CRUD are TUI-adapter logic (mirroring controllers/allowlist.py)
// and live here in Go.
package allowlist

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"

	"agent-sandbox-tui/internal/bridge"
	"agent-sandbox-tui/internal/paths"
)

// Rule is one original allowlist line, tagged with its source. JSON tags match
// the bridge output so MergeJSON unmarshals directly.
type Rule struct {
	Source   string `json:"source"`
	Kind     string `json:"kind"`
	Raw      string `json:"raw"`
	Host     string `json:"host"`
	Ports    string `json:"ports"`
	Category string `json:"category"`
}

// Bound is a coverage group of overlapping rules; superset = most permissive.
type Bound struct {
	Members       []Rule
	Superset      Rule
	SupersetIndex int
	MemberIndices []int
}

// ID is the stable key: "|".join(sorted("src:kind:host:ports")).
func (b Bound) ID() string {
	parts := make([]string, len(b.Members))
	for i, m := range b.Members {
		parts[i] = fmt.Sprintf("%s:%s:%s:%s", m.Source, m.Kind, m.Host, m.Ports)
	}
	sort.Strings(parts)
	return strings.Join(parts, "|")
}

// IsMulti reports whether the bound has more than one member.
func (b Bound) IsMulti() bool { return len(b.Members) > 1 }

// ---- presentation helpers (TUI adapter) ----

// FileFor mirrors file_for.
func FileFor(r *Rule) string {
	main := "allowed_domains.conf"
	if r.Kind != "domain" {
		main = "allowed_ips.conf"
	}
	if r.Source == "project" {
		return main
	}
	if r.Category != "" {
		return r.Category + ".conf"
	}
	return main
}

// OverlapFor mirrors overlap_for (presentation label, cross-source only).
func OverlapFor(rule *Rule, all []Rule) string {
	dims := map[string]bool{}
	for i := range all {
		other := &all[i]
		if other == rule {
			continue
		}
		if other.Source == rule.Source {
			continue
		}
		if other.Kind != rule.Kind {
			continue
		}
		if rule.Kind == "domain" {
			rh, oh := rule.Host, other.Host
			if rh == oh {
				dims["domain"] = true
				if rule.Ports != other.Ports && rule.Ports != "" && other.Ports != "" {
					dims["port"] = true
				}
			}
			if strings.HasPrefix(rh, "*.") && strings.HasSuffix(oh, rh[1:]) {
				dims["domain"] = true
			}
			if strings.HasPrefix(oh, "*.") && strings.HasSuffix(rh, oh[1:]) {
				dims["domain"] = true
			}
		} else {
			if rule.Host == other.Host {
				dims["ip"] = true
				if rule.Ports != other.Ports {
					dims["port"] = true
				}
			}
		}
	}
	if len(dims) == 0 {
		return "-"
	}
	var keys []string
	for k := range dims {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return strings.Join(keys, ", ")
}

// ---- reads via the Python bridge ----

type mergeJSON struct {
	Rules []Rule `json:"rules"`
	Bound []struct {
		MemberIndices []int  `json:"member_indices"`
		SupersetIndex int    `json:"superset_index"`
		ID            string `json:"id"`
		IsMulti       bool   `json:"is_multi"`
	} `json:"bounds"`
}

// ParseMerge decodes the bridge's merge JSON into rules + bounds.
func ParseMerge(data []byte) (rules []Rule, bounds []Bound, err error) {
	var m mergeJSON
	if err := json.Unmarshal(data, &m); err != nil {
		return nil, nil, fmt.Errorf("parse merge json: %w", err)
	}
	bounds = make([]Bound, 0, len(m.Bound))
	for _, b := range m.Bound {
		members := make([]Rule, len(b.MemberIndices))
		for i, idx := range b.MemberIndices {
			if idx >= 0 && idx < len(m.Rules) {
				members[i] = m.Rules[idx]
			}
		}
		sup := Rule{}
		if len(members) > 0 {
			sup = members[0]
		}
		if b.SupersetIndex >= 0 && b.SupersetIndex < len(m.Rules) {
			sup = m.Rules[b.SupersetIndex]
		}
		bounds = append(bounds, Bound{
			Members:       members,
			Superset:      sup,
			SupersetIndex: b.SupersetIndex,
			MemberIndices: append([]int(nil), b.MemberIndices...),
		})
	}
	return m.Rules, bounds, nil
}

// MergedView returns all source-tagged rules (baseline + project) for projectID.
func MergedView(env paths.Env, projectID string) []Rule {
	data, err := bridge.MergeJSON(paths.BaselineDir(env), paths.ProjectRulesDir(env, projectID), projectID)
	if err != nil {
		return nil
	}
	rules, _, _ := ParseMerge(data)
	return rules
}

// LoadBaseline returns baseline rules only (empty project id).
func LoadBaseline(env paths.Env) []Rule {
	rules := MergedView(env, "")
	out := rules[:0]
	for _, r := range rules {
		if r.Source == "baseline" {
			out = append(out, r)
		}
	}
	return out
}

// BoundsFor returns coverage bounds for the project's merged view.
func BoundsFor(env paths.Env, projectID string) []Bound {
	data, err := bridge.MergeJSON(paths.BaselineDir(env), paths.ProjectRulesDir(env, projectID), projectID)
	if err != nil {
		return nil
	}
	_, bounds, _ := ParseMerge(data)
	return bounds
}

// ---- file helpers (shared by categories + CRUD) ----

type confEntry struct{ name, path string }

func listConfDir(dir string) []confEntry {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return nil
	}
	var out []confEntry
	for _, e := range entries {
		if e.IsDir() || !strings.HasSuffix(e.Name(), ".conf") || strings.HasPrefix(e.Name(), ".") {
			continue
		}
		out = append(out, confEntry{e.Name(), filepath.Join(dir, e.Name())})
	}
	sort.Slice(out, func(i, j int) bool { return out[i].name < out[j].name })
	return out
}

func isFile(p string) bool {
	info, err := os.Stat(p)
	return err == nil && !info.IsDir()
}
