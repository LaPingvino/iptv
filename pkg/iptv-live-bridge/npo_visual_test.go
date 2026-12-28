package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
)

// TestNPOVisualLive asks NPO for Radio 2's visual radio and fetches the
// master playlist the redirect leads to. It needs the network: NPO_LIVE=1.
func TestNPOVisualLive(t *testing.T) {
	if os.Getenv("NPO_LIVE") == "" {
		t.Skip("NPO_LIVE=1 to ask NPO")
	}
	rec := httptest.NewRecorder()
	serveNPOVisual(rec, httptest.NewRequest(http.MethodGet, "/iptv/nl/radio2.m3u8", nil), "radio2")
	loc := rec.Header().Get("Location")
	if rec.Code != http.StatusFound || loc == "" {
		t.Fatalf("got %d %q", rec.Code, rec.Body.String())
	}
	resp, err := http.Get(loc)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	b, _ := io.ReadAll(resp.Body)
	if !strings.Contains(string(b), "#EXT-X-STREAM-INF") || !strings.Contains(string(b), "1920x1080") {
		t.Fatalf("not a 1080p master playlist: %.300s", b)
	}
}
