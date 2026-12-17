# Music Library for Navidrome

Browse and search a [Navidrome](https://www.navidrome.org/) library in Home Assistant, monitor scans and listening activity, and return music choices to automations. This is an independent community integration with no affiliation to the Navidrome project.

The integration registers **one media source, one service device, and zero media players**. Select an existing speaker or the web browser in **Media**. Your player integration keeps responsibility for playback, volume, queueing and grouping. This project uses the [Home Assistant media source interface](https://contributors.home-assistant.io/core/integrations/media-source/) and the [Navidrome Subsonic API](https://www.navidrome.org/docs/developers/subsonic-api/).

## Install

Use Home Assistant **2026.12.0 or later**. Version 1 supports one Navidrome server and one shared account. If another integration uses the `navidrome` domain, back it up and remove it before installing. Two integrations cannot share that directory.

1. Choose one installation method.
   - **HACS** — In HACS, open the three-dot menu, select **Custom repositories**, paste this repository’s GitHub URL and select **Integration**. Add the repository and download **Navidrome Library**.
   - **Manual** — Download the source ZIP from **Code → Download ZIP** and extract it. Copy only `custom_components/navidrome` into the Home Assistant configuration directory, usually `/config`, preserving your other components. Check that `/config/custom_components/navidrome/manifest.json` exists.
2. Restart Home Assistant. Open **Settings → Devices & services → Add integration → Navidrome**.
3. Enter the HTTPS server URL without `/app/` or `/rest/`, for example `https://music.home.example`. Preserve a configured base path. Enter a **Navidrome** username and either its password or its API key. Older releases such as 0.54.4 use the password option. A NAS or Home Assistant password will not work here.
4. For a private certificate authority, select its **public root certificate** in **CA certificate**. Leave the field empty if Home Assistant already trusts the server. Submit the form.
5. Go to **Media → Navidrome**, browse or search, then pick a track. Select **Web browser** first to check the source before testing speakers.

### Private certificates

Home Assistant connects to Navidrome independently of your browser. If your home network has a private CA, Home Assistant may need its public root even when your browser already trusts the site. Verify the root with the administrator of your CA. Choose one PEM or DER certificate (`.pem`, `.crt`, `.cer` or `.der`, up to 64 KiB). Never upload a private key or a server certificate.

The upload applies automatically. The integration checks the certificate, verifies HTTPS and tests your login before saving the public certificate in the Navidrome config entry. It keeps hostname verification enabled and limits trust to this client. The repository and public downloads contain no certificates.

- **Upgrade from v1.0.0** — Existing installations can keep using `/config/navidrome-ca.pem`. If the file is present during a new setup, select **Reuse existing private CA** to use it.
- **Replace a certificate** — Choose **Reconfigure**, enter your login and select the new root. A new upload takes precedence over a saved certificate or a manual file. Renewing the server certificate under the same trusted CA usually requires no action.
- **Return to default trust** — Leave the upload empty and clear **Reuse existing private CA**. The change takes effect only after the server verifies successfully.

## Playback and access

- Browse recently added, recently played and most played albums, favorites, artists, albums, genres, playlists, radio stations and a random selection under Discover. Large folders have **Next page** links. Use the search box at the Navidrome root for tracks, artists and albums.
- Expand albums and playlists to select individual tracks. An automation can iterate their track results if its target player supports a queue. The integration never takes over the player's queue.
- Artwork and audio are relayed through authenticated Home Assistant endpoints. Home Assistant signs the playback path for compatible players. The player must reach the Home Assistant URL and trust its HTTPS certificate if applicable. A private Navidrome root is needed only by Home Assistant. Stations use the HTTP(S) stream URL supplied by the station directly.
- The relay passes through the stream Navidrome supplies and honors single byte ranges when available. Codec support depends on the client and Navidrome transcoding settings. This integration does not scrobble plays or change favorites.
- Everyone with access to the media source can see the configured account's library, playlists and favorites. Use a dedicated account with the intended library access. Only use an administrator account if you want the scan button accessible in Home Assistant. Protect your config-entry storage and backups.

## Monitoring

The device has binary sensors for online status and scanning, plus sensors for version, track count, album count, artist count, last scan, reported scan error, active listeners and listening sessions. Online reflects the last successful poll. A server that does not report scan errors leaves that sensor unknown. The scan button appears for administrators.

Listening and scanner data refresh every 30 seconds. Listener counts are distinct usernames in Navidrome's reported sessions. Clients may report late or omit activity. By default only counts are exposed. Under **Configure**, opt into specific usernames separated by commas. Each selected user's sensor shows one title and a `sessions` attribute with all their reported tracks. Names and listening details may remain in Home Assistant history after you disable them.

Library counts refresh after scans and hourly. Tracks are summed from album song counts and artists come from the artist index. The first completed inventory establishes a baseline. A full scan in progress retains the previous counts. The integration has no access to the host filesystem. An unexpected drop is a reason to investigate the share. Check the actual mount separately.

## Actions and events

Use **Developer tools → Actions** or capture each action with `response_variable`. All discovery actions return data without starting playback. Item results contain `id`, `kind`, `media_content_id`, `media_content_type`, `playable`, and available metadata. Pass a playable item's ID to Home Assistant's `media_player.play_media`. In templates use `result['items']` to avoid a dictionary method name collision.

| Action | Inputs and result |
| --- | --- |
| `navidrome.get_random_song` | Optional `genre`. Zero or one track in `items`. |
| `navidrome.get_random_album` | A random `album` and ordered tracks in `items`. |
| `navidrome.get_album` | `album_id` from a result or event. Returns the album and tracks. |
| `navidrome.search` | `query` and optional `limit` per type. Artists, albums and tracks. |
| `navidrome.get_recently_added` | Newest albums first. |
| `navidrome.get_unplayed_albums` | Albums without plays for this account at the last catalog refresh. |
| `navidrome.get_favorites` | Starred artists, albums and tracks. |
| `navidrome.get_playlists` | Playlist names and IDs available to the account. |
| `navidrome.get_playlist` | `playlist_id` from the list action. Returns ordered tracks. |
| `navidrome.get_similar_songs` | `song_id` and optional `limit`. Results depend on available metadata. |
| `navidrome.get_lyrics` | `song_id`. Returns `lyrics` with language and lines when available. |

List actions for recently added albums, unplayed albums, favorites, playlists and playlist tracks take optional `limit` (1–100, default 20) and `offset` (default 0).

| Event | Data in addition to `entry_id` |
| --- | --- |
| `navidrome_scan_finished` | Last scan timestamp, error if reported, and library totals. Detected from a scan ending or the last-scan timestamp advancing. |
| `navidrome_library_changed` | `previous` and `current` track, artist and album totals, plus `albums_added` and `albums_removed`. |
| `navidrome_album_added` | Album result with `id`, name and artist. Limited to the newest 25 additions per refresh. |

The baseline is in memory. Changes that occur while Home Assistant is stopped are included in the next baseline without generating historical events.

## Examples

- Paste [Play a random song](examples/play_random_song.yaml) into a new Home Assistant script using **Edit in YAML**. Pick your existing player and optionally enter a genre. An empty selection stops the script without changing playback.
- Paste [Warn about a large library drop](examples/library_alert.yaml) into a new automation. It posts a persistent notification if a nonempty library loses at least half its tracks.

## Troubleshooting and removal

If connection setup fails, check DNS and HTTPS from the Home Assistant host, including the private root and the server name. Verify Navidrome has indexed music and the account can see it. For a working browser but silent speakers, check speaker access to Home Assistant, player media-source support and the audio format. Use **Reconfigure** after changing the hostname or login. If using a manual CA file, reload the integration after replacing the file.

To uninstall, remove the Navidrome config entry, remove the integration through HACS or delete only `custom_components/navidrome`, and restart Home Assistant. Remove the optional CA file only if unused. Navidrome, its music files and existing player integrations are independent of this component.

## Development

Use Python 3.14.2+ on Linux and a fresh virtual environment. The tests start an isolated HTTPS fixture with a temporary certificate and simulated music data. No production credentials or network speakers are needed.

```sh
python -m pip install -r requirements-test.txt
python -m pytest -q
ruff check .
ruff format --check .
python tools/package.py
```

The installation archive is in `dist/`. For a separate local bundle use `python tools/package.py --ca /path/to/public-root.pem --fingerprint SHA256_HEX`. The fingerprint is the SHA-256 digest of the DER certificate. The private bundle and any PEM files are excluded from Git.
