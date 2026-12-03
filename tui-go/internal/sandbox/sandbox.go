// Package sandbox mirrors tui/controllers/sandbox.py: list/start/stop/exec/
// remove/info, all via podman + the start-script handover.
package sandbox

import (
	"fmt"
	"os/exec"
	"strings"

	"agent-sandbox-tui/internal/state"
)

const (
	Running  = "running"
	Stopped  = "stopped"
	Creating = "creating"
	None     = "none"
)

// Row mirrors SandboxRow.
type Row struct {
	Profile  state.Profile
	Status   string
	Container string
}

// ContainerPrefix = "{projectName}-{harness}-".
func ContainerPrefix(projectName, harness string) string {
	return projectName + "-" + harness + "-"
}

func allContainers() map[string]string {
	out, err := exec.Command("podman", "ps", "-a", "--format", "{{.Names}}\t{{.State}}").Output()
	if err != nil {
		return nil
	}
	m := map[string]string{}
	for _, line := range strings.Split(string(out), "\n") {
		parts := strings.SplitN(line, "\t", 2)
		if len(parts) == 2 {
			m[parts[0]] = parts[1]
		}
	}
	return m
}

// ListRowsFast uses a single podman ps call for all profiles.
func ListRowsFast() []Row {
	cont := allContainers()
	var rows []Row
	for _, prof := range state.Load() {
		prefix := ContainerPrefix(prof.ProjectName, prof.Harness)
		name := ""
		for n := range cont {
			if strings.HasPrefix(n, prefix) {
				name = n
				break
			}
		}
		status := None
		if name != "" {
			if cont[name] == "running" {
				status = Running
			} else {
				status = Stopped
			}
		}
		rows = append(rows, Row{Profile: prof, Status: status, Container: name})
	}
	return rows
}

// ListRows uses a per-profile podman ps call.
func ListRows() []Row {
	var rows []Row
	for _, prof := range state.Load() {
		_, container, status := lookup(prof)
		rows = append(rows, Row{Profile: prof, Status: status, Container: container})
	}
	return rows
}

func lookup(prof state.Profile) (string, string, string) {
	prefix := ContainerPrefix(prof.ProjectName, prof.Harness)
	out, err := exec.Command("podman", "ps", "-a", "--format", "{{.Names}}\t{{.State}}").Output()
	if err != nil {
		return prof.ProjectName, "", None
	}
	for _, line := range strings.Split(string(out), "\n") {
		parts := strings.SplitN(line, "\t", 2)
		if len(parts) != 2 {
			continue
		}
		name, st := parts[0], parts[1]
		if strings.HasPrefix(name, prefix) {
			status := Stopped
			if st == "running" {
				status = Running
			}
			return prof.ProjectName, name, status
		}
	}
	return prof.ProjectName, "", None
}

// StartArgv builds the agent_sandbox_start.py argv for this profile.
func StartArgv(prof state.Profile) []string {
	argv := []string{"python3", state.StartScript(), "--harness", prof.Harness}
	if prof.Flags.IPv6 {
		argv = append(argv, "--ipv6")
	}
	if prof.Flags.BypassEgress {
		argv = append(argv, "--bypass-egress")
	}
	return argv
}

// Start writes the handover (cwd = project_path) and updates last_started.
func Start(prof state.Profile) {
	state.UpdateLastStarted(prof.ID)
	_ = state.WriteHandover(StartArgv(prof), prof.ProjectPath)
}

// ExecArgv returns podman exec -it <container> sh, or nil if no container.
func ExecArgv(prof state.Profile) []string {
	_, name, _ := lookup(prof)
	if name == "" {
		return nil
	}
	return []string{"podman", "exec", "-it", name, "sh"}
}

// Stop the profile's container.
func Stop(prof state.Profile) (bool, string) {
	_, name, _ := lookup(prof)
	if name == "" {
		return false, "no running container"
	}
	out, err := exec.Command("podman", "stop", name).CombinedOutput()
	return err == nil, strings.TrimSpace(string(out))
}

// Remove stops (if running), podman rm -f, then unregisters the profile.
func Remove(prof state.Profile) (bool, string) {
	_, container, status := lookup(prof)
	if container != "" {
		if status == Running {
			_ = exec.Command("podman", "stop", container).Run()
		}
		out, err := exec.Command("podman", "rm", "-f", container).CombinedOutput()
		if err != nil {
			return false, strings.TrimSpace(string(out))
		}
	}
	state.Remove(prof.ID)
	return true, "removed"
}

// Info gathers container/image/instance info for the info screen.
func Info(prof state.Profile) map[string]string {
	_, container, status := lookup(prof)
	data := map[string]string{
		"profile":   prof.ProjectPath,
		"harness":   prof.Harness,
		"container": container,
		"status":    status,
		"image":     "",
		"instance":  "",
		"ip":        "",
		"net":       "",
		"secrets":   "",
		"sessions":  "",
		"trust":     "",
		"last_started": prof.LastStarted,
	}
	if container != "" {
		out, err := exec.Command("podman", "inspect", "--format",
			"{{.ImageName}}|{{.NetworkSettings.Networks}}", container).Output()
		if err == nil {
			s := strings.TrimSpace(string(out))
			parts := strings.SplitN(s, "|", 2)
			data["image"] = parts[0]
			if len(parts) > 1 {
				data["net"] = parts[1]
			}
		}
	}
	return data
}

// (Info exposes the scalar fields the info screen displays directly; the Python
// version stored the Profile object under "profile" but only used its scalar
// fields, which are inlined here.)
var _ = fmt.Sprintf
