// Package shquote provides shell quoting matching Python's shlex.quote.
package shquote

import "strings"

func isSafe(s string) bool {
	if s == "" {
		return false
	}
	for _, r := range s {
		switch {
		case r >= 'a' && r <= 'z',
			r >= 'A' && r <= 'Z',
			r >= '0' && r <= '9':
		case r == '_' || r == '.' || r == '/' || r == '-' || r == '=' || r == ':' || r == ',':
		default:
			return false
		}
	}
	return true
}

// Quote returns a shell-safe form of s, matching shlex.quote.
func Quote(s string) string {
	if isSafe(s) {
		return s
	}
	return "'" + strings.ReplaceAll(s, "'", "'\"'\"'") + "'"
}
