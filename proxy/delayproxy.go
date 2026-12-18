// delayproxy delays the byte streams of chosen etcd members without admin rights.
//
// It is the Docker-free replacement for netem (docs/phases.md, D6). Every TCP
// connection that has a member at one end passes through this process once:
//
//   - client traffic: each member has a front port; the proxy forwards it to the
//     member's real client port;
//   - peer traffic: each member sends its outgoing peer connections to its own
//     forward port (SOCKS5, set per process with the standard HTTP_PROXY
//     variable), and the proxy tunnels them to the target member's real peer
//     port. The listening port names the sender, and the SOCKS5 request names
//     the receiver. Only members' peer ports are accepted as targets.
//
// A member's delay d is applied to every byte in each direction of every
// connection that member is an end of: a chunk read at time t is written at
// t + d, in order. So a message to the member arrives d late and its reply
// leaves d late, as with netem on both ends of the member's link.
//
// A new connection also pays for its handshake, as it would under netem, where
// the opening packet and its answer are each delayed before any data can leave:
// the first data from the side that opened a connection is written no earlier
// than 3d after the connection was accepted (handshake out, handshake back, then
// the data's own delay).
//
// Control (HTTP, loopback only):
//
//	GET  /state                    current delays and counters
//	POST /delay?member=etcd2&ms=7  set one member's delay; answers with /state
//
// Linux only: waits use nanosleep, which is accurate to well under 1 ms; Go's
// own timers can fire up to 1 ms late on an idle process.
//
// The lateness counters in /state say how late each writer woke compared with
// the chunk's due time. They do not include the time a chunk waited before the
// proxy read it, so they are not proof that the applied delay equals d: the
// round trip measured from outside (the collector's probe) is.
package main

import (
	"bufio"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"os/signal"
	"runtime"
	"sort"
	"strconv"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
)

type memberConfig struct {
	ClientFront string `json:"client_front"` // the load client connects here
	ClientReal  string `json:"client_real"`  // the member's own client listener
	PeerReal    string `json:"peer_real"`    // the member's own peer listener
	Forward     string `json:"forward"`      // the member's outgoing peer connections come here (SOCKS5)
}

type config struct {
	Control string                  `json:"control"`
	Members map[string]memberConfig `json:"members"`
}

type member struct {
	name      string
	cfg       memberConfig
	delayNs   atomic.Int64
	connsOpen atomic.Int64
	connsAll  atomic.Int64
	chunks    atomic.Int64
	bytes     atomic.Int64
}

// How late a chunk was written, compared with its due time. The first bucket
// holds chunks written within 0.1 ms; the last holds everything over 5 ms.
var lateEdgesUs = []int64{100, 250, 500, 1000, 2000, 5000}

type counters struct {
	late      [7]atomic.Int64 // len(lateEdgesUs) + 1 buckets
	lateMaxUs atomic.Int64
	queueFull atomic.Int64 // times a reader had to wait for room in its queue
	dialFail  atomic.Int64
	acceptErr atomic.Int64 // failed accepts (for example out of file descriptors)
	refused   atomic.Int64 // forward requests that were not a connection to a member's peer port
}

var (
	members = map[string]*member{}
	byPeer  = map[string]*member{}
	stats   counters
	started = time.Now()
)

// Chunks one direction of one connection may hold while they wait. At the top
// delay of 20 ms a direction would need 200,000 chunks a second to fill it; a
// reader that finds it full waits, and the wait is counted (queue_full).
const queueLen = 4096

type chunk struct {
	data []byte
	due  time.Time
}

func delayOf(ends []*member) time.Duration {
	var d int64
	for _, m := range ends {
		if v := m.delayNs.Load(); v > d {
			d = v
		}
	}
	return time.Duration(d)
}

func sleepUntil(due time.Time) {
	for {
		w := time.Until(due)
		if w <= 0 {
			return
		}
		ts := syscall.NsecToTimespec(int64(w))
		_ = syscall.Nanosleep(&ts, nil) // an interrupted sleep is retried by the loop
	}
}

func observeLate(d time.Duration) {
	us := d.Microseconds()
	i := sort.Search(len(lateEdgesUs), func(k int) bool { return us <= lateEdgesUs[k] })
	stats.late[i].Add(1)
	for {
		old := stats.lateMaxUs.Load()
		if us <= old || stats.lateMaxUs.CompareAndSwap(old, us) {
			return
		}
	}
}

// pump copies src to dst, holding each chunk for the ends' current delay.
// abort closes both connections; it is called when a write fails. opened is
// when the connection was accepted, for the direction that carries the opening
// side's data, and the zero time for the other direction.
func pump(dst net.Conn, src io.Reader, ends []*member, abort func(), opened time.Time) {
	q := make(chan chunk, queueLen)
	go func() {
		buf := make([]byte, 64<<10)
		for {
			n, err := src.Read(buf)
			if n > 0 {
				d := delayOf(ends)
				due := time.Now().Add(d)
				if !opened.IsZero() {
					if handshake := opened.Add(3 * d); handshake.After(due) {
						due = handshake
					}
				}
				c := chunk{data: append([]byte(nil), buf[:n]...), due: due}
				select {
				case q <- c:
				default:
					stats.queueFull.Add(1)
					q <- c
				}
				for _, m := range ends {
					m.chunks.Add(1)
					m.bytes.Add(int64(n))
				}
			}
			if err != nil {
				close(q)
				return
			}
		}
	}()
	failed := false
	for c := range q {
		if failed {
			continue // keep draining so the reader can finish
		}
		sleepUntil(c.due)
		observeLate(time.Since(c.due))
		if _, err := dst.Write(c.data); err != nil {
			failed = true
			abort()
		}
	}
	if tc, ok := dst.(*net.TCPConn); ok && !failed {
		_ = tc.CloseWrite() // pass the sender's end-of-stream on, after its delayed data
	}
}

// tunnel joins a (the side that dialled, read through ar) and b (the target).
// opened is when a's connection was accepted.
func tunnel(a net.Conn, ar io.Reader, b net.Conn, ends []*member, opened time.Time) {
	for _, m := range ends {
		m.connsOpen.Add(1)
		m.connsAll.Add(1)
	}
	var once sync.Once
	abort := func() { once.Do(func() { _ = a.Close(); _ = b.Close() }) }
	var wg sync.WaitGroup
	wg.Add(2)
	go func() { defer wg.Done(); pump(b, ar, ends, abort, opened) }()
	go func() { defer wg.Done(); pump(a, b, ends, abort, time.Time{}) }()
	wg.Wait()
	abort()
	for _, m := range ends {
		m.connsOpen.Add(-1)
	}
}

func dial(addr string) (net.Conn, error) {
	c, err := net.DialTimeout("tcp", addr, 5*time.Second)
	if err != nil {
		stats.dialFail.Add(1)
	}
	return c, err
}

// serveFront forwards a member's front client port to its real client port.
func serveFront(l net.Listener, m *member) {
	for {
		c, err := l.Accept()
		if err != nil {
			stats.acceptErr.Add(1)
			time.Sleep(10 * time.Millisecond)
			continue
		}
		opened := time.Now()
		go func() {
			up, err := dial(m.cfg.ClientReal)
			if err != nil {
				_ = c.Close()
				return
			}
			tunnel(c, c, up, []*member{m}, opened)
		}()
	}
}

// socks5Target performs the server side of a SOCKS5 handshake without
// authentication (RFC 1928) and returns the address the client asks to reach.
// It answers only the greeting; the caller sends the final reply.
func socks5Target(c net.Conn, br *bufio.Reader) (string, error) {
	head := make([]byte, 2)
	if _, err := io.ReadFull(br, head); err != nil {
		return "", err
	}
	if head[0] != 5 {
		return "", errors.New("not SOCKS5")
	}
	if _, err := io.CopyN(io.Discard, br, int64(head[1])); err != nil { // the offered methods
		return "", err
	}
	if _, err := c.Write([]byte{5, 0}); err != nil { // method 0: no authentication
		return "", err
	}
	req := make([]byte, 4) // version, command, reserved, address type
	if _, err := io.ReadFull(br, req); err != nil {
		return "", err
	}
	if req[0] != 5 || req[1] != 1 { // only CONNECT
		return "", errors.New("unsupported SOCKS5 command")
	}
	var host string
	switch req[3] {
	case 1, 4: // IPv4, IPv6
		b := make([]byte, map[byte]int{1: 4, 4: 16}[req[3]])
		if _, err := io.ReadFull(br, b); err != nil {
			return "", err
		}
		host = net.IP(b).String()
	case 3: // a name, length-prefixed
		n := make([]byte, 1)
		if _, err := io.ReadFull(br, n); err != nil {
			return "", err
		}
		b := make([]byte, n[0])
		if _, err := io.ReadFull(br, b); err != nil {
			return "", err
		}
		host = string(b)
	default:
		return "", errors.New("unsupported SOCKS5 address type")
	}
	port := make([]byte, 2)
	if _, err := io.ReadFull(br, port); err != nil {
		return "", err
	}
	return net.JoinHostPort(host, strconv.Itoa(int(port[0])<<8|int(port[1]))), nil
}

// socks5Reply sends the final SOCKS5 reply: 0 succeeded, 2 not allowed, 5 refused.
func socks5Reply(c net.Conn, code byte) error {
	_, err := c.Write([]byte{5, code, 0, 1, 0, 0, 0, 0, 0, 0})
	return err
}

// serveForward accepts one member's outgoing peer connections as SOCKS5
// requests and tunnels each to the target member's real peer port.
func serveForward(l net.Listener, src *member) {
	for {
		c, err := l.Accept()
		if err != nil {
			stats.acceptErr.Add(1)
			time.Sleep(10 * time.Millisecond)
			continue
		}
		opened := time.Now()
		go func() {
			br := bufio.NewReader(c)
			_ = c.SetReadDeadline(time.Now().Add(10 * time.Second))
			target, err := socks5Target(c, br)
			_ = c.SetReadDeadline(time.Time{})
			dst := byPeer[target]
			if err != nil || dst == nil {
				stats.refused.Add(1)
				if err == nil {
					_ = socks5Reply(c, 2)
				}
				_ = c.Close()
				return
			}
			up, err := dial(dst.cfg.PeerReal)
			if err != nil {
				_ = socks5Reply(c, 5)
				_ = c.Close()
				return
			}
			if err := socks5Reply(c, 0); err != nil {
				_ = c.Close()
				_ = up.Close()
				return
			}
			ends := []*member{src, dst}
			if src == dst {
				ends = ends[:1]
			}
			tunnel(c, br, up, ends, opened)
		}()
	}
}

func state() map[string]any {
	ms := map[string]any{}
	for name, m := range members {
		ms[name] = map[string]any{
			"delay_ms":    float64(m.delayNs.Load()) / 1e6,
			"conns_open":  m.connsOpen.Load(),
			"conns_total": m.connsAll.Load(),
			"chunks":      m.chunks.Load(),
			"bytes":       m.bytes.Load(),
		}
	}
	late := make([]int64, len(stats.late))
	for i := range stats.late {
		late[i] = stats.late[i].Load()
	}
	return map[string]any{
		"members":       ms,
		"late_edges_us": lateEdgesUs,
		"late_counts":   late,
		"late_max_us":   stats.lateMaxUs.Load(),
		"queue_full":    stats.queueFull.Load(),
		"dial_failures": stats.dialFail.Load(),
		"accept_errors": stats.acceptErr.Load(),
		"threads":       threadCount(),
		"refused":       stats.refused.Load(),
		"uptime_s":      time.Since(started).Seconds(),
		"pid":           os.Getpid(),
	}
}

// threadCount is the number of OS threads of this process (0 if unreadable).
func threadCount() int {
	entries, err := os.ReadDir("/proc/self/task")
	if err != nil {
		return 0
	}
	return len(entries)
}

func writeState(w http.ResponseWriter) {
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(state())
}

func control(addr string) {
	mux := http.NewServeMux()
	mux.HandleFunc("/state", func(w http.ResponseWriter, r *http.Request) { writeState(w) })
	mux.HandleFunc("/delay", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			http.Error(w, "POST only", http.StatusMethodNotAllowed)
			return
		}
		m := members[r.URL.Query().Get("member")]
		ms, err := strconv.ParseFloat(r.URL.Query().Get("ms"), 64)
		if m == nil || err != nil || !(ms >= 0 && ms <= 10000) { // written so that NaN fails
			http.Error(w, "need member=<name> and ms=<0..10000>", http.StatusBadRequest)
			return
		}
		m.delayNs.Store(int64(ms * 1e6))
		writeState(w)
	})
	log.Fatal(http.ListenAndServe(addr, mux))
}

func main() {
	if len(os.Args) != 2 {
		fmt.Fprintln(os.Stderr, "usage: delayproxy <config.json>")
		os.Exit(2)
	}
	// A writer waiting in nanosleep keeps its scheduler slot until Go's monitor
	// takes it back, and Go makes only as many slots as there are CPUs. On a
	// 2-CPU host two waiting writers could then hold up every other connection,
	// including those of members with no delay. With many more slots than
	// writers that can wait at once, a free slot is always there. Each waiting
	// writer already has its own thread, so this adds no threads.
	runtime.GOMAXPROCS(64)
	raw, err := os.ReadFile(os.Args[1])
	if err != nil {
		log.Fatal(err)
	}
	var cfg config
	if err := json.Unmarshal(raw, &cfg); err != nil {
		log.Fatal(err)
	}
	for name, mc := range cfg.Members {
		m := &member{name: name, cfg: mc}
		members[name] = m
		byPeer[mc.PeerReal] = m
	}
	// Listen on every port before serving any, so a caller that sees the control
	// port answer knows all the others are open.
	type bound struct {
		l       net.Listener
		m       *member
		forward bool
	}
	var listeners []bound
	for _, m := range members {
		for _, x := range []struct {
			addr    string
			forward bool
		}{{m.cfg.ClientFront, false}, {m.cfg.Forward, true}} {
			l, err := net.Listen("tcp", x.addr)
			if err != nil {
				log.Fatal(err)
			}
			listeners = append(listeners, bound{l, m, x.forward})
		}
	}
	for _, b := range listeners {
		if b.forward {
			go serveForward(b.l, b.m)
		} else {
			go serveFront(b.l, b.m)
		}
	}
	go control(cfg.Control)
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, syscall.SIGTERM, syscall.SIGINT)
	<-sig
}
