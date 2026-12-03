package allowlist

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"agent-sandbox-tui/internal/bridge"
	"agent-sandbox-tui/internal/paths"
)

// writeConf writes an allowlist file (creating parents).
func writeConf(t *testing.T, path, body string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(body), 0o644); err != nil {
		t.Fatal(err)
	}
}

// TestBridgeScenarios exercises the Python bridge's bound grouping for the
// design-doc cases: *.docker.com covers a strict subdomain; disjoint ports
// don't group; *.github.com does NOT group with the bare github.com.
func TestBridgeScenarios(t *testing.T) {
	base := t.TempDir()
	proj := t.TempDir()
	writeConf(t, filepath.Join(base, "allowed_domains.conf"), strings.Join([]string{
		"*.docker.com:443",
		"*.amazontrust.com:443",
		"*.amazontrust.com:80",
		"*.github.com:443",
		"github.com:443",
	}, "\n")+"\n")
	writeConf(t, filepath.Join(proj, "allowed_domains.conf"), "production.cloudflare.docker.com:443\n")

	data, err := bridge.MergeJSON(base, proj, "test")
	if err != nil {
		t.Skipf("bridge unavailable: %v", err)
	}
	_, bounds, err := ParseMerge(data)
	if err != nil {
		t.Fatal(err)
	}
	if len(bounds) != 5 {
		t.Fatalf("expected 5 bounds, got %d", len(bounds))
	}
	var docker *Bound
	for i := range bounds {
		if bounds[i].IsMulti() {
			docker = &bounds[i]
		}
	}
	if docker == nil {
		t.Fatal("expected one multi bound (docker), got none")
	}
	if docker.Superset.Host != "*.docker.com" {
		t.Fatalf("docker superset = %q, want *.docker.com", docker.Superset.Host)
	}
	if len(docker.Members) != 2 {
		t.Fatalf("docker members = %d, want 2", len(docker.Members))
	}
}

// TestBridgeCorpus runs the bridge against the live baseline corpus and checks
// it returns rules + bounds (smoke — the bridge IS merge_allowlist, so this
// validates wiring, not parity).
func TestBridgeCorpus(t *testing.T) {
	env, err := paths.LoadEnv()
	if err != nil {
		t.Skipf("paths.env unavailable: %v", err)
	}
	bounds := BoundsFor(env, "")
	if len(bounds) == 0 {
		t.Fatal("expected non-zero bounds for the live baseline corpus")
	}
	rules := LoadBaseline(env)
	if len(rules) == 0 {
		t.Fatal("expected non-zero baseline rules")
	}
	// At least one multi bound should exist on the real corpus (docker, etc.).
	anyMulti := false
	for _, b := range bounds {
		if b.IsMulti() {
			anyMulti = true
		}
	}
	if !anyMulti {
		t.Errorf("expected at least one multi bound on the corpus")
	}
}
