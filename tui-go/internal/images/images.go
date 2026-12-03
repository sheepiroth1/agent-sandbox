// Package images mirrors tui/controllers/images.py: inventory, cascade,
// build argv. podman-based.
package images

import (
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strconv"
	"strings"

	"agent-sandbox-tui/internal/paths"
)

const (
	SandboxBase = "localhost/sandbox-base:latest"
	Gateway     = "localhost/egress-gateway:latest"
)

// Row mirrors ImageRow.
type Row struct {
	Name    string
	State   string
	Size    string
	Built   string
	Section string
	Harness string
}

func podman(args ...string) string {
	c := exec.Command("podman", args...)
	out, err := c.Output()
	if err != nil {
		return ""
	}
	return string(out)
}

func inspectField(image, field string) string {
	return strings.TrimSpace(podman("inspect", "--format", field, image))
}

func exists(image string) bool {
	return exec.Command("podman", "image", "exists", image).Run() == nil
}

func isFile(p string) bool {
	info, err := os.Stat(p)
	return err == nil && !info.IsDir()
}

// ListHarnesses returns sorted harness names (subdirs of HARNESS_LAYER_DIR
// containing a Containerfile).
func ListHarnesses(env paths.Env) []string {
	hdir := paths.HarnessLayerDir(env)
	entries, err := os.ReadDir(hdir)
	if err != nil {
		return nil
	}
	var out []string
	for _, e := range entries {
		if !e.IsDir() {
			continue
		}
		if isFile(filepath.Join(hdir, e.Name(), "Containerfile")) {
			out = append(out, e.Name())
		}
	}
	sort.Strings(out)
	return out
}

func fmtSize(s string) string {
	n, err := strconv.ParseInt(strings.TrimSpace(s), 10, 64)
	if err != nil {
		if s == "" {
			return "-"
		}
		return s
	}
	if n >= 1_000_000_000 {
		return strconv.FormatFloat(float64(n)/1e9, 'f', 2, 64) + " GB"
	}
	if n >= 1_000_000 {
		return strconv.FormatFloat(float64(n)/1e6, 'f', 0, 64) + " MB"
	}
	return strconv.FormatInt(n/1000, 10) + " KB"
}

func fmtDate(s string) string {
	if s == "" {
		return "-"
	}
	if len(s) >= 10 {
		return s[:10]
	}
	return s
}

// Inventory mirrors images.inventory.
func Inventory(env paths.Env) []Row {
	var rows []Row
	hlist := ListHarnesses(env)
	seen := map[string]bool{}
	fixed := append(append([]string{SandboxBase}, harnessRefs(hlist)...), Gateway)
	for _, ref := range fixed {
		if seen[ref] {
			continue
		}
		seen[ref] = true
		if !exists(ref) {
			rows = append(rows, Row{Name: ref, State: "missing", Size: "-", Built: "-", Section: "compulsory"})
			continue
		}
		rows = append(rows, Row{
			Name: ref, State: "current",
			Size:    fmtSize(inspectField(ref, "{{.Size}}")),
			Built:   fmtDate(inspectField(ref, "{{.Created}}")),
			Section: "compulsory",
		})
	}
	for _, h := range hlist {
		out := podman("image", "ls", "--format", "{{.Repository}}:{{.Tag}}\t{{.Size}}\t{{.Created}}", "localhost/"+h)
		for _, line := range strings.Split(out, "\n") {
			parts := strings.SplitN(line, "\t", 3)
			if len(parts) < 3 {
				continue
			}
			ref := parts[0]
			if ref == "localhost/"+h+":latest" {
				continue
			}
			rows = append(rows, Row{
				Name: ref, State: projectState(ref),
				Size: fmtSize(parts[1]), Built: fmtDate(parts[2]),
				Section: "project", Harness: h,
			})
		}
	}
	return rows
}

func harnessRefs(hlist []string) []string {
	out := make([]string, len(hlist))
	for i, h := range hlist {
		out[i] = "localhost/" + h + ":latest"
	}
	return out
}

func projectState(ref string) string {
	if !strings.Contains(ref, ":") {
		return "stale"
	}
	if exists(ref) {
		return "current"
	}
	return "stale"
}

func projectRefs(harness string) []string {
	out := podman("image", "ls", "--format", "{{.Repository}}:{{.Tag}}", "localhost/"+harness)
	var refs []string
	for _, l := range strings.Split(out, "\n") {
		l = strings.TrimSpace(l)
		if l != "" && l != "localhost/"+harness+":latest" {
			refs = append(refs, l)
		}
	}
	return refs
}

// CascadeAffected mirrors images.cascade_affected.
func CascadeAffected(env paths.Env, imageRef string) []string {
	hlist := ListHarnesses(env)
	if imageRef == SandboxBase {
		out := harnessRefs(hlist)
		for _, h := range hlist {
			out = append(out, projectRefs(h)...)
		}
		return out
	}
	for _, h := range hlist {
		if imageRef == "localhost/"+h+":latest" {
			return projectRefs(h)
		}
	}
	return nil
}

// BuildArgv mirrors images.build_argv → nil if no build command.
func BuildArgv(env paths.Env, imageRef string, rebuild bool) []string {
	build := filepath.Join(paths.RepoRoot(), "image_build", "build_sandbox_image.py")
	argv := []string{"python3", build}
	hlist := ListHarnesses(env)
	switch {
	case imageRef == SandboxBase:
		argv = append(argv, "--sandbox-base")
	case imageRef == Gateway:
		return nil
	default:
		matched := false
		for _, h := range hlist {
			if imageRef == "localhost/"+h+":latest" {
				argv = append(argv, "--harness", h)
				matched = true
				break
			}
		}
		if !matched {
			for _, h := range hlist {
				if strings.HasPrefix(imageRef, "localhost/"+h+"/") {
					argv = append(argv, "--harness", h)
					repo := imageRef
					if i := strings.LastIndex(repo, ":"); i >= 0 {
						repo = repo[:i]
					}
					argv = append(argv, "--project", repo)
					matched = true
					break
				}
			}
		}
		if !matched {
			return nil
		}
	}
	if rebuild {
		argv = append(argv, "--rebuild")
	}
	return argv
}
