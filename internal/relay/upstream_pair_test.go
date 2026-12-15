package relay

import (
	"bytes"
	"log/slog"
	"net"
	"net/netip"
	"strings"
	"sync"
	"testing"

	"github.com/pion/webrtc/v4"
)

func TestUpstreamSelectedPairLogging(t *testing.T) {
	var output bytes.Buffer
	s := &pionSession{logger: slog.New(slog.NewJSONHandler(&output, nil)).With("media_session_id", "opaque")}
	l := &leg{name: "peer-b"}
	pair := &webrtc.ICECandidatePair{Local: &webrtc.ICECandidate{Address: "192.0.2.99", Typ: webrtc.ICECandidateTypeHost}, Remote: &webrtc.ICECandidate{Address: "198.51.100.5", Port: 443, Protocol: webrtc.ICEProtocolTCP, Typ: webrtc.ICECandidateTypeHost}}
	s.logUpstreamSelectedPair(l, pair)
	s.logUpstreamSelectedPair(l, pair)
	pair.Remote.Address = "2001:db8::5"
	s.logUpstreamSelectedPair(l, pair)
	pair.Remote.Address = "198.51.100.5"
	s.logUpstreamSelectedPair(l, pair)
	s.logUpstreamSelectedPair(&leg{name: "peer-b2"}, pair)
	lines := strings.Split(strings.TrimSpace(output.String()), "\n")
	if len(lines) != 4 {
		t.Fatalf("expected four selection events, got %d", len(lines))
	}
	for _, line := range lines {
		for _, expected := range []string{"INFO", "relay upstream selected candidate pair", "media_session_id", "remote_candidate_type", "local_candidate_type", "remote_port", "protocol", "direct"} {
			if !strings.Contains(line, expected) {
				t.Errorf("missing %q", expected)
			}
		}
		if strings.Contains(line, "192.0.2.99") {
			t.Error("local address logged")
		}
	}
	if !strings.Contains(lines[1], "2001:db8::5") {
		t.Error("IPv6 endpoint absent")
	}
}

func TestUpstreamTunnelSelectionAndTeardown(t *testing.T) {
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer listener.Close()
	var output bytes.Buffer
	s := &pionSession{logger: slog.New(slog.NewJSONHandler(&output, nil))}
	l := &leg{name: "peer-b", tunnels: []*tcpCandidateTunnel{{listener: listener, target: netip.MustParseAddrPort("198.51.100.9:443")}}}
	a := listener.Addr().(*net.TCPAddr)
	pair := &webrtc.ICECandidatePair{Local: &webrtc.ICECandidate{}, Remote: &webrtc.ICECandidate{Address: a.IP.String(), Port: uint16(a.Port)}}
	s.logUpstreamSelectedPair(l, pair)
	if text := output.String(); !strings.Contains(text, "198.51.100.9") || !strings.Contains(text, `"route":"tunnel"`) || strings.Contains(text, "127.0.0.1") {
		t.Error("incorrect or unsafe tunnel endpoint")
	}
	output.Reset()
	pair.Remote.Port++
	s.logUpstreamSelectedPair(l, pair)
	if text := output.String(); !strings.Contains(text, "unavailable") || strings.Contains(text, "remote_ip") || strings.Contains(text, "127.0.0.1") {
		t.Error("unmatched loopback exposed")
	}
	var wg sync.WaitGroup
	wg.Add(2)
	go func() {
		defer wg.Done()
		for i := 0; i < 100; i++ {
			s.logUpstreamSelectedPair(l, pair)
		}
	}()
	go func() { defer wg.Done(); l.tunnelsMu.Lock(); l.tunnels = nil; l.tunnelsMu.Unlock() }()
	wg.Wait()
}
