# plyrics

Synced Spotify lyrics for the Linux terminal. One short phrase fills the screen, with the current word highlighted in peach.

> [!NOTE]
> This project was almost entirely vibe-coded.

```text
█▄  █                           █    ▀
█▀▄ █ ▄▀▀▀▄ ▄▀▀▀▄ █▀▀▀▄    ▄▀▀▀ █ ▄▀ █ ▄▀▀▀▄ ▄▀▀▀
█  ██ █▀▀▀▀ █   █ █   █     ▀▀▄ █▀▄  █ █▀▀▀▀  ▀▀▄
▀   ▀  ▀▀▀   ▀▀▀  ▀   ▀    ▀▀▀  ▀  ▀ ▀  ▀▀▀  ▀▀▀
```

## Try it

Use Python 3.10 or newer with `curses` and a UTF-8 terminal. The offline demo uses only the Python standard library.

```sh
git clone https://github.com/ploxeyy445/plyrics.git
cd plyrics
python3 plyrics.py --demo
```

For live playback, install [playerctl](https://github.com/altdesktop/playerctl) with your distribution's package manager. Start a song in the Spotify desktop app in the same Linux session, then run `python3 plyrics.py`.

To run `plyrics` from anywhere, keep the clone in place and link the script into a directory on your PATH.

```sh
mkdir -p ~/.local/bin
chmod +x plyrics.py
ln -s "$PWD/plyrics.py" ~/.local/bin/plyrics
```

## Controls

| Key | Action |
| --- | --- |
| `t` | Switch between pixel lettering and your terminal font |
| `h` | Toggle word highlighting |
| `→` or `+` | Show lyrics 0.1 seconds earlier |
| `←` or `-` | Show lyrics 0.1 seconds later |
| `0` | Reset the current song's timing adjustment |
| `r` | Retry the lyric lookup |
| `q` or Esc | Quit |

Start with `--plain` for your terminal font or `--no-highlight` for steady colors. You can combine either option with `--demo`.

## Timing and privacy

Plyrics reads the local playback position through playerctl. For uncached tracks it sends song metadata (title, artist and, when available, album and duration) to [LRCLIB](https://lrclib.net/) to find synced lyrics. It needs no Spotify API key.

Word timings come from enhanced LRC files when available. For line-only timestamps, plyrics estimates the pace within each line. A saved timing adjustment shifts the whole track.

Lyrics and per-song adjustments stay in `~/.cache/plyrics/`. Plyrics also reads existing `Artist - Title.lrc` files under `~/.local/share/lrc-tools/lyrics/spotify/`.

## Blank screen?

The display stays empty while waiting for Spotify, during some instrumental breaks, and when synced lyrics are unavailable. Try `playerctl -p spotify metadata` to verify that Spotify is visible. If the demo works but one song stays blank, try another track or press `r` to retry.

## Tests

Run `python3 -m unittest` from the project directory. Tests run offline.
