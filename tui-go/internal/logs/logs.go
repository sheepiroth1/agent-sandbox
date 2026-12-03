// Package logs is a stub mirroring tui/controllers/logs.py — the egress gateway
// does not yet emit a structured per-connection log.
package logs

// Entry mirrors LogEntry.
type Entry struct {
	Date   string
	Host   string
	Port   string
	Hits   int
	Status string // "allowed" | "blocked"
}

// TailGateway is a stub → nil (pending backend support).
func TailGateway(n int) []Entry { return nil }
