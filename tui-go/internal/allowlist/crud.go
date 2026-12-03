// Category helpers + line-oriented write-back + env-based wrappers, mirroring
// the TUI-facing half of controllers/allowlist.py.
package allowlist

import (
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"

	"agent-sandbox-tui/internal/paths"
)

// CategoryFile is a baseline .conf file (main catch-all or a .d slug).
type CategoryFile struct {
	Name string // "" for catch-all, else the .d stem
	Path string
	Kind string // "domain" | "ip"
}

// BaselineCategoryFiles mirrors baseline_category_files.
func BaselineCategoryFiles(env paths.Env, kind string) []CategoryFile {
	bdir := paths.BaselineDir(env)
	mainName := "allowed_domains.conf"
	dirName := "allowed_domains.d"
	if kind != "domain" {
		mainName = "allowed_ips.conf"
		dirName = "allowed_ips.d"
	}
	var out []CategoryFile
	main := filepath.Join(bdir, mainName)
	if isFile(main) {
		out = append(out, CategoryFile{Name: "", Path: main, Kind: kind})
	}
	ddir := filepath.Join(bdir, dirName)
	for _, e := range listConfDir(ddir) {
		out = append(out, CategoryFile{Name: strings.TrimSuffix(e.name, ".conf"), Path: e.path, Kind: kind})
	}
	return out
}

var slugRe = regexp.MustCompile(`[^a-z0-9._-]`)

// CreateCategory mirrors create_category: slugify, create both .d files.
func CreateCategory(env paths.Env, name string) (string, error) {
	slug := strings.Trim(slugRe.ReplaceAllString(strings.ToLower(name), "-"), "-")
	if slug == "" {
		return "", fmt.Errorf("empty category slug")
	}
	bdir := paths.BaselineDir(env)
	for _, kind := range []string{"domain", "ip"} {
		dirName := "allowed_domains.d"
		if kind != "domain" {
			dirName = "allowed_ips.d"
		}
		dir := filepath.Join(bdir, dirName)
		if err := os.MkdirAll(dir, 0o755); err != nil {
			return "", err
		}
		p := filepath.Join(dir, slug+".conf")
		if isFile(p) {
			return "", fmt.Errorf("category %s already exists", slug)
		}
		header := fmt.Sprintf("# %s allowlist (created by agent-sandbox TUI)\n", slug)
		if err := os.WriteFile(p, []byte(header), 0o644); err != nil {
			return "", err
		}
	}
	return filepath.Join(bdir, "allowed_domains.d", slug+".conf"), nil
}

// ---- line write-back (preserves comments) ----

func appendLine(path, line string) error {
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return err
	}
	b, _ := os.ReadFile(path)
	text := string(b)
	if text != "" && !strings.HasSuffix(text, "\n") {
		text += "\n"
	}
	text += line + "\n"
	return os.WriteFile(path, []byte(text), 0o644)
}

func removeLine(path, line string) error {
	b, err := os.ReadFile(path)
	if err != nil {
		return err
	}
	lines := strings.Split(string(b), "\n")
	var out []string
	for _, l := range lines {
		if strings.TrimSpace(l) == strings.TrimSpace(line) {
			continue
		}
		out = append(out, l)
	}
	body := strings.Join(out, "\n")
	if body != "" {
		body += "\n"
	}
	return os.WriteFile(path, []byte(body), 0o644)
}

func replaceLine(path, old, new string) error {
	b, err := os.ReadFile(path)
	if err != nil {
		return err
	}
	lines := strings.Split(string(b), "\n")
	for i, l := range lines {
		if strings.TrimSpace(l) == strings.TrimSpace(old) {
			lines[i] = new
		}
	}
	body := strings.Join(lines, "\n")
	if body != "" {
		body += "\n"
	}
	return os.WriteFile(path, []byte(body), 0o644)
}

func projectFile(env paths.Env, projectID, kind string) string {
	fname := "allowed_domains.conf"
	if kind != "domain" {
		fname = "allowed_ips.conf"
	}
	return filepath.Join(paths.ProjectRulesDir(env, projectID), fname)
}

func findCategoryFile(env paths.Env, kind, category string) (string, error) {
	for _, cf := range BaselineCategoryFiles(env, kind) {
		if cf.Name == category {
			return cf.Path, nil
		}
	}
	return "", fmt.Errorf("unknown category: %s", category)
}

// ---- project CRUD ----

func AddProject(env paths.Env, projectID, kind, entry string) error {
	kind = normalizeKind(kind)
	return appendLine(projectFile(env, projectID, kind), entry)
}

func EditProject(env paths.Env, projectID, kind, old, new string) error {
	kind = normalizeKind(kind)
	return replaceLine(projectFile(env, projectID, kind), old, new)
}

func DeleteProject(env paths.Env, projectID, kind, entry string) error {
	kind = normalizeKind(kind)
	return removeLine(projectFile(env, projectID, kind), entry)
}

// ---- baseline CRUD ----

func AddBaseline(env paths.Env, category, kind, entry string) error {
	kind = normalizeKind(kind)
	p, err := findCategoryFile(env, kind, category)
	if err != nil {
		return err
	}
	return appendLine(p, entry)
}

func EditBaseline(env paths.Env, kind, old, new, oldCat, newCat string) error {
	kind = normalizeKind(kind)
	if oldCat == newCat {
		p, err := findCategoryFile(env, kind, oldCat)
		if err != nil {
			return err
		}
		return replaceLine(p, old, new)
	}
	// remove from old, add to new
	if p, err := findCategoryFile(env, kind, oldCat); err == nil {
		_ = removeLine(p, old)
	}
	return AddBaseline(env, newCat, kind, new)
}

func DeleteBaseline(env paths.Env, kind, category, entry string) error {
	kind = normalizeKind(kind)
	p, err := findCategoryFile(env, kind, category)
	if err != nil {
		return err
	}
	return removeLine(p, entry)
}

// normalizeKind maps form shorthand to file kind ("ip-cidr" → "ip").
func normalizeKind(k string) string {
	k = strings.ToLower(strings.TrimSpace(k))
	switch k {
	case "d", "domain":
		return "domain"
	case "i", "ip", "c", "ip-cidr":
		return "ip"
	}
	return k
}

// ---- env-based read wrappers live in allowlist.go (bridge-backed) ----

// Suppress unused import in pure stub builds.
var _ = sort.Strings
