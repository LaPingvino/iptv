package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"regexp"
	"strings"
	"sync"
	"time"
)

// NPO visual radio (/iptv/nl/radio2.m3u8): the station's live page carries a
// play-api token URL; that gives an npoplayer token, and npoplayer's
// stream-link a signed HLS URL (no DRM) valid for a day. The bridge resolves
// it (cached ten minutes) and redirects there: the master's variant paths
// are relative and carry the CDN token, so the player needs nothing more.

var npoVisualPages = map[string]string{
	"radio2": "https://www.nporadio2.nl/live",
}

var npoTokenURL = regexp.MustCompile(`"tokenUrl":"(https://play-api\.nporadio\.nl/play/[A-Za-z0-9._-]+)"`)

type npoVisualEntry struct {
	url string
	at  time.Time
}

var npoVisualCache = struct {
	sync.Mutex
	m map[string]npoVisualEntry
}{m: map[string]npoVisualEntry{}}

func npoVisualURL(ctx context.Context, station string) (string, error) {
	page, ok := npoVisualPages[station]
	if !ok {
		return "", fmt.Errorf("no NPO visual radio %q", station)
	}
	npoVisualCache.Lock()
	if e, ok := npoVisualCache.m[station]; ok && time.Since(e.at) < 10*time.Minute {
		npoVisualCache.Unlock()
		return e.url, nil
	}
	npoVisualCache.Unlock()

	do := func(method, u, auth, body string) ([]byte, error) {
		cctx, cancel := context.WithTimeout(ctx, 15*time.Second)
		defer cancel()
		var rd io.Reader
		if body != "" {
			rd = strings.NewReader(body)
		}
		req, _ := http.NewRequestWithContext(cctx, method, u, rd)
		req.Header.Set("User-Agent", kickUA)
		if auth != "" {
			req.Header.Set("Authorization", auth)
		}
		if body != "" {
			req.Header.Set("Content-Type", "application/json")
		}
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			return nil, err
		}
		defer resp.Body.Close()
		if resp.StatusCode != http.StatusOK {
			return nil, fmt.Errorf("HTTP %d from %s", resp.StatusCode, u)
		}
		return io.ReadAll(io.LimitReader(resp.Body, 4<<20))
	}

	html, err := do(http.MethodGet, page, "", "")
	if err != nil {
		return "", err
	}
	m := npoTokenURL.FindSubmatch(html)
	if m == nil {
		return "", errors.New("no play token URL on " + page)
	}
	b, err := do(http.MethodGet, string(m[1]), "", "")
	if err != nil {
		return "", err
	}
	var pt struct {
		PlayerToken string `json:"playerToken"`
	}
	if err := json.Unmarshal(b, &pt); err != nil || pt.PlayerToken == "" {
		return "", fmt.Errorf("no player token from play-api: %v", err)
	}
	body, _ := json.Marshal(map[string]string{"profileName": "hls", "drmType": "widevine", "referrerUrl": page})
	b, err = do(http.MethodPost, "https://prod.npoplayer.nl/stream-link", pt.PlayerToken, string(body))
	if err != nil {
		return "", err
	}
	var sl struct {
		Stream struct {
			StreamURL string `json:"streamURL"`
		} `json:"stream"`
	}
	if err := json.Unmarshal(b, &sl); err != nil || sl.Stream.StreamURL == "" {
		return "", fmt.Errorf("no stream URL from npoplayer: %v", err)
	}
	npoVisualCache.Lock()
	npoVisualCache.m[station] = npoVisualEntry{url: sl.Stream.StreamURL, at: time.Now()}
	npoVisualCache.Unlock()
	log.Printf("[NPO] %s visual radio resolved", station)
	return sl.Stream.StreamURL, nil
}

func serveNPOVisual(w http.ResponseWriter, r *http.Request, station string) {
	u, err := npoVisualURL(r.Context(), station)
	if err != nil {
		log.Printf("[NPO] %s: %v", station, err)
		http.Error(w, err.Error(), http.StatusBadGateway)
		return
	}
	w.Header().Set("Cache-Control", "no-cache")
	http.Redirect(w, r, u, http.StatusFound)
}
