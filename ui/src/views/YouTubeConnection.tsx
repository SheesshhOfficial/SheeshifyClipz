import { useEffect, useState } from "react";
import { ExternalLink, Youtube } from "lucide-react";
import { youtube, YouTubeConnection, YouTubeChannel } from "../api";
import { Section } from "../components/ui";

export function channelLabel(channel: YouTubeChannel) {
  return channel.handle ? `${channel.title} (${channel.handle})` : channel.title;
}

export default function YouTubeConnectionSettings() {
  const [connection, setConnection] = useState<YouTubeConnection | null>(null);
  const [url, setUrl] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    const load = () => youtube.channel().then((result) => {
      if (!active) return;
      setConnection(result);
      if (result.channel || result.error) setUrl("");
    }).catch((e: Error) => { if (active) setError(e.message); });
    void load();
    const timer = url ? window.setInterval(load, 1500) : undefined;
    return () => { active = false; window.clearInterval(timer); };
  }, [url]);

  async function connect(file: File) {
    setBusy(true);
    setUrl("");
    setError("");
    try {
      let credentials: unknown;
      try { credentials = JSON.parse(await file.text()); }
      catch { throw new Error("Choose the OAuth Desktop client JSON downloaded from Google Cloud."); }
      const result = await youtube.connect(credentials);
      setUrl(result.url);
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }

  async function disconnect() {
    setBusy(true);
    setError("");
    try { setConnection(await youtube.disconnect()); }
    catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }

  return <Section icon={<Youtube size={18} />} title="YouTube channel">
    <div className="col">
      {connection?.channel && <div className="row sp wrap">
        <a href={`https://www.youtube.com/channel/${connection.channel.id}`} target="_blank" rel="noreferrer">{channelLabel(connection.channel)} <ExternalLink size={13} /></a>
        <button className="btn sm" disabled={busy} onClick={disconnect}>Disconnect</button>
      </div>}
      {connection?.can_disconnect && !connection.channel && <div><button className="btn sm" disabled={busy} onClick={disconnect}>Clear saved connection</button></div>}
      {connection && !connection.can_disconnect && <>
        <p className="muted small" style={{ margin: 0 }}>Enable YouTube Data API v3 in a Google Cloud project, then create an OAuth client of type Desktop app. Select its downloaded JSON below.</p>
        <div className="row wrap">
          <label className="field">
            <span className="lbl">Google OAuth client JSON</span>
            <input className="input" type="file" accept=".json,application/json" disabled={busy} onChange={(e) => {
              const file = e.currentTarget.files?.[0];
              e.currentTarget.value = "";
              if (file) void connect(file);
            }} />
          </label>
          <a href="https://console.cloud.google.com/apis/credentials" target="_blank" rel="noreferrer">Google Cloud credentials <ExternalLink size={13} /></a>
        </div>
        {url && <div><a className="btn primary" href={url} target="_blank" rel="noreferrer">Continue with Google <ExternalLink size={14} /></a></div>}
      </>}
      {(error || connection?.error) && <p role="alert" className="yt-error">{error || connection?.error}</p>}
      {!connection && !error && <span className="muted small">Checking connection…</span>}
    </div>
  </Section>;
}
