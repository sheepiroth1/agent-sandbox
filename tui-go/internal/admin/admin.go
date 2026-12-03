// Package admin mirrors tui/controllers/admin.py: parse + run `:command`s.
package admin

import (
	"os/exec"
	"path/filepath"
	"strings"
	"time"

	"agent-sandbox-tui/internal/paths"
)

// Cmd mirrors AdminCmd.
type Cmd struct {
	Argv        []string
	Confirm     bool
	Description string
	Stream      bool
}

func script(parts ...string) string {
	root := paths.RepoRoot()
	return filepath.Join(append([]string{root}, parts...)...)
}

// Parse mirrors admin.parse → *Cmd (nil if unrecognized).
func Parse(line string) *Cmd {
	line = strings.TrimSpace(line)
	if strings.HasPrefix(line, ":") {
		line = strings.TrimSpace(line[1:])
	}
	parts := strings.Fields(line)
	if len(parts) == 0 {
		return nil
	}
	cmd := parts[0]
	args := parts[1:]
	build := script("image_build", "build_sandbox_image.py")
	startGW := script("egress", "gateway", "start_gateway.py")
	stopGW := script("egress", "gateway", "stop_gateway.sh")
	gc := script("egress", "gc_instances.py")

	switch cmd {
	case "build":
		if len(args) == 0 {
			return nil
		}
		target := args[0]
		switch {
		case target == "sandbox-base":
			return &Cmd{Argv: []string{"python3", build, "--sandbox-base"}, Stream: true, Description: "build sandbox-base"}
		case target == "harness" && len(args) >= 2:
			return &Cmd{Argv: []string{"python3", build, "--harness", args[1]}, Stream: true, Description: "build harness " + args[1]}
		case target == "project" && len(args) >= 2:
			return &Cmd{Argv: []string{"python3", build, "--harness", "pi", "--project", args[1]}, Stream: true, Description: "build project " + args[1]}
		}
		return nil
	case "gateway":
		if len(args) == 0 {
			return nil
		}
		switch args[0] {
		case "start":
			return &Cmd{Argv: []string{"python3", startGW}, Description: "gateway start"}
		case "stop":
			return &Cmd{Argv: []string{"sh", stopGW}, Confirm: true, Description: "gateway stop"}
		case "restart":
			return &Cmd{Argv: []string{"sh", "-c", stopGW + " && python3 " + startGW}, Confirm: true, Description: "gateway restart"}
		}
		return nil
	case "gc_instances":
		return &Cmd{Argv: []string{"python3", gc}, Confirm: true, Description: "gc_instances"}
	case "image":
		if len(args) > 0 && args[0] == "prune" {
			return &Cmd{Argv: []string{"podman", "image", "prune", "-f"}, Confirm: true, Description: "image prune"}
		}
		return nil
	case "status":
		return &Cmd{Argv: []string{"true"}, Description: "status (see summary)"}
	}
	return nil
}

// Run mirrors admin.run → (ok, output).
func Run(c *Cmd) (bool, string) {
	c2 := exec.Command(c.Argv[0], c.Argv[1:]...)
	c2.WaitDelay = 60 * time.Second
	out, err := c2.CombinedOutput()
	return err == nil, strings.TrimSpace(string(out))
}
