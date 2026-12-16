import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";
import { fmtSec } from "../services/api.js";

let apiPromise = null;
/** Muat YouTube IFrame Player API sekali saja. */
function loadYouTubeApi() {
  if (window.YT && window.YT.Player) return Promise.resolve(window.YT);
  if (!apiPromise) {
    apiPromise = new Promise((resolve, reject) => {
      const prev = window.onYouTubeIframeAPIReady;
      window.onYouTubeIframeAPIReady = () => { prev && prev(); resolve(window.YT); };
      const s = document.createElement("script");
      s.src = "https://www.youtube.com/iframe_api";
      s.async = true;
      s.onerror = () => { apiPromise = null; reject(new Error("Pemutar YouTube tidak dapat dimuat (periksa koneksi internet).")); };
      document.head.appendChild(s);
    });
  }
  return apiPromise;
}

const YT_ERRORS = {
  2: "ID video YouTube tidak valid.",
  5: "Video tidak dapat diputar di pemutar HTML5.",
  100: "Video tidak ditemukan (dihapus atau privat).",
  101: "Pemilik video tidak mengizinkan pemutaran tersemat. Buka di YouTube atau tunggu unduhan selesai lalu pakai sumber \"File unduhan\".",
  150: "Pemilik video tidak mengizinkan pemutaran tersemat. Buka di YouTube atau tunggu unduhan selesai lalu pakai sumber \"File unduhan\".",
};

/**
 * Pemutar YouTube tersemat dengan antarmuka yang sama seperti VideoPlayer:
 * ref: seek(t), playRange(a, b), currentTime(), pause(). onDuration(d) dipanggil saat durasi diketahui.
 */
const YouTubePlayer = forwardRef(function YouTubePlayer({ videoId, markers = [], duration, onDuration }, ref) {
  const host = useRef(null);
  const player = useRef(null);
  const range = useRef(null);
  const [t, setT] = useState(0);
  const [dur, setDurState] = useState(duration || 0);
  const durRef = useRef(duration || 0);
  const setDur = (d) => { durRef.current = d; setDurState(d); };
  const [err, setErr] = useState(null);

  useImperativeHandle(ref, () => ({
    seek: (s) => { range.current = null; player.current?.seekTo?.(s, true); },
    playRange: (a, b) => {
      if (!player.current?.seekTo) return;
      range.current = { a, b };
      player.current.seekTo(a, true);
      player.current.playVideo();
    },
    currentTime: () => (player.current?.getCurrentTime ? player.current.getCurrentTime() : 0),
    pause: () => player.current?.pauseVideo?.(),
  }));

  useEffect(() => {
    let alive = true;
    setErr(null);
    loadYouTubeApi().then((YT) => {
      if (!alive || !host.current) return;
      const el = document.createElement("div");
      host.current.innerHTML = "";
      host.current.appendChild(el);
      player.current = new YT.Player(el, {
        videoId,
        width: "100%",
        playerVars: { rel: 0, modestbranding: 1, playsinline: 1 },
        events: {
          onReady: (e) => {
            const d = e.target.getDuration();
            if (d) { setDur(d); onDuration && onDuration(d); }
          },
          onError: (e) => setErr(YT_ERRORS[e.data] || `Video YouTube tidak dapat diputar (kode ${e.data}).`),
        },
      });
    }).catch((e) => alive && setErr(e.message));
    const timer = setInterval(() => {
      const p = player.current;
      if (!p?.getCurrentTime) return;
      const cur = p.getCurrentTime();
      setT(cur);
      if (!durRef.current) {
        const d = p.getDuration?.();
        if (d) { setDur(d); onDuration && onDuration(d); }
      }
      if (range.current && cur >= range.current.b) {
        p.pauseVideo();
        range.current = null;
      }
    }, 200);
    return () => {
      alive = false;
      clearInterval(timer);
      try { player.current?.destroy?.(); } catch { /* abaikan */ }
      player.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [videoId]);

  const total = duration || dur || 0;
  return (
    <div className="player">
      <div className="yt-frame" ref={host} />
      {err && <div className="player-err">{err}</div>}
      {total > 0 && (
        <div className="player-track" onClick={(e) => {
          const r = e.currentTarget.getBoundingClientRect();
          range.current = null;
          player.current?.seekTo?.(((e.clientX - r.left) / r.width) * total, true);
        }}>
          {markers.map((m, i) => (
            <div key={i} className={`track-mark ${m.className || ""}`} title={m.title}
              style={{ left: `${(m.start / total) * 100}%`, width: `${Math.max(0.4, ((m.end - m.start) / total) * 100)}%` }} />
          ))}
          <div className="track-head" style={{ left: `${(t / total) * 100}%` }} />
        </div>
      )}
      <div className="player-time mono">{fmtSec(t)} / {fmtSec(total)}</div>
    </div>
  );
});

export default YouTubePlayer;
