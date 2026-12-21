#!/usr/bin/env python3
"""Full-screen Spotify lyrics for Linux terminals."""
import argparse
from bisect import bisect_right
import curses
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import queue
import re
from statistics import median
import subprocess
import threading
import time
import unicodedata
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError

LEGACY = Path.home() / '.local/share/lrc-tools/lyrics/spotify'
CACHE = Path.home() / '.cache/plyrics'
STAMP = re.compile(r'\[(\d+):(\d+(?:[.:]\d+)?)\]')
DEMO = """[00:00]Neon skies
[00:04]Take the long way home
[00:08]Every window glows
[00:12]As the city slows
[00:16]One last train
[00:20]Then the rain"""

@dataclass(frozen=True)
class Track:
    artist: str
    title: str
    album: str
    duration: int

def clean(s):
    return ''.join(c for c in s if c.isprintable()).strip()

@dataclass(frozen=True)
class Cue:
    start: float
    text: str
    times: tuple = ()

def groups(words):
    """Keep common short connectors with the word that follows."""
    at = 0
    connectors = {'the', 'a', 'an', 'to', 'my', 'your', 'our', 'of', 'and', 'in', 'on'}
    while at < len(words):
        left = len(words) - at
        size = min(left, 3)
        if left == 4:
            size = 2
        elif left >= 5:
            second, third = words[at+1:at+3]
            if second.endswith((',', '.', '!', '?', ';', ':')) or (
                third.casefold() in connectors and second.casefold() not in connectors
            ) or len(' '.join(words[at:at+3])) > 17:
                size = 2
        yield at, ' '.join(words[at:at+size])
        at += size

WORD_TIME = re.compile(r'<(\d+):(\d+(?:[.:]\d+)?)>')

def seconds(m, s):
    return 60*int(m) + float(s.replace(':', '.'))

def parse(lrc):
    offset = re.search(r'\[offset:\s*([+-]?\d+)\]', lrc, re.I)
    shift = int(offset[1])/1000 if offset else 0
    lines = []
    for row in lrc.splitlines():
        starts = [seconds(m, s)-shift for m, s in STAMP.findall(row)]
        if not starts:
            continue
        body = STAMP.sub('', row)
        pieces = WORD_TIME.split(body)
        timed = [(starts[0], clean(pieces[0]))]
        for j in range(1, len(pieces), 3):
            timed.append((seconds(pieces[j], pieces[j+1])-shift, clean(pieces[j+2])))
        timed = [(t, word) for t, word in timed if word]
        exact = len(pieces)>1 and timed and all(len(w.split()) == 1 for _, w in timed)
        text = ' '.join(w for _,w in timed) if exact else clean(WORD_TIME.sub('', body))
        for start in starts:
            times = tuple(t + (start-starts[0]) for t,_ in timed) if exact else ()
            if times and tuple(sorted(times)) != times:
                times = ()
            lines.append(Cue(times[0] if times else start, text, times))
            if times and not clean(pieces[-1]):
                end = seconds(pieces[-3], pieces[-2])-shift + (start-starts[0])
                if end > times[-1]:
                    lines.append(Cue(end, ''))
    # Some files include a blank marker at exactly the next lyric.
    unique = {}
    for line in lines:
        if line.text or line.start not in unique:
            unique[line.start] = line
    return sorted(unique.values(), key=lambda line: line.start)

FORMAT = '\x1f'.join('{{'+k+'}}' for k in
                     ('artist','title','album','mpris:length','position','status'))

def playback():
    try:
        p = subprocess.run(['playerctl','-p','spotify','metadata','-f',FORMAT],
                           capture_output=True, text=True, timeout=1)
        if p.returncode:
            return None, 0, clean(p.stderr) or 'Waiting for Spotify'
        artist,title,album,length,pos,state = p.stdout.rstrip('\n').split('\x1f')
        if not title or state == 'Stopped':
            return None, 0, 'Play a track in Spotify'
        track = Track(clean(artist),clean(title),clean(album),round(int(length or 0)/1e6))
        return track, int(pos)/1e6, state
    except FileNotFoundError:
        return None, 0, 'Install playerctl to connect to Spotify'
    except (ValueError, subprocess.TimeoutExpired, OSError):
        return None, 0, 'Waiting for Spotify playback data'

def api(endpoint, **params):
    url = 'https://lrclib.net/api/'+endpoint+'?'+urlencode(params)
    try:
        with urlopen(Request(url, headers={'User-Agent':'Plyrics/1.0 (Linux terminal lyrics)'}),timeout=6) as r:
            return json.load(r)
    except HTTPError as e:
        if e.code == 404:
            return None
        raise

def track_key(t):
    return hashlib.sha256(repr(t).encode()).hexdigest()

def saved_offset(track):
    try:
        value = float((CACHE / (track_key(track)+'.offset')).read_text())
        return value if -30 <= value <= 30 else 0
    except (OSError, ValueError):
        return 0

def save_offset(track, value):
    try:
        CACHE.mkdir(parents=True, exist_ok=True)
        (CACHE / (track_key(track)+'.offset')).write_text(str(value))
    except OSError:
        pass

def lookup(t):
    key = track_key(t)
    path = CACHE / (key+'.lrc')
    name = f'{t.artist} - {t.title}'.replace('/','_')+'.lrc'
    for file in (LEGACY / name, path):
        try:
            lines = parse(file.read_text(errors='replace'))
            if lines:
                return lines, 'Local'
        except OSError:
            pass
    args = dict(artist_name=t.artist, track_name=t.title)
    hit = api('get', **args, album_name=t.album, duration=t.duration) if t.album and t.duration else None
    if hit and hit.get('instrumental'):
        return [], 'Instrumental'
    lines = parse((hit or {}).get('syncedLyrics') or '')
    if not lines:
        results = api('search', **args) or []
        def distance(item):
            return abs(float(item.get('duration') or 0)-t.duration)
        for item in sorted(results, key=distance):
            if t.duration and distance(item)>4:
                continue
            if item['trackName'].casefold() != t.title.casefold():
                continue
            lines = parse(item.get('syncedLyrics') or '')
            if lines:
                hit = item
                break
    if not lines:
        return [], 'No synced lyrics found'
    try:
        CACHE.mkdir(parents=True,exist_ok=True)
        path.write_text(hit['syncedLyrics'])
    except OSError:
        pass
    return lines, 'LRCLIB'

def fetch(track, results, token):
    try:
        lines, _ = lookup(track)
        results.put((token, phrases(lines, track.duration), False))
    except (OSError, ValueError, KeyError, TypeError):
        results.put((token, [], True))

def phrases(lines, duration):
    """Use real word timestamps when available, otherwise estimate within a line."""
    rates = {}
    for i, (line, following) in enumerate(zip(lines, lines[1:])):
        count = len(line.text.split())
        if count >= 4 and not line.times:
            rates[i] = (following.start-line.start)/count
    pace = min(0.65, median(rates.values()) if rates else 0.45)
    cues = []
    for i, line in enumerate(lines):
        words = line.text.split()
        if not words:
            cues.append(line)
            continue
        start = line.start
        end = lines[i+1].start if i+1 < len(lines) else duration
        nearby = [rates[j] for j in range(i-3, i+4) if j in rates and j != i]
        local = min(0.75, median(nearby + [pace, pace]))
        span = min(end-start, len(words)*local*1.15) if end > start else len(words)*local
        times = line.times
        if not times:
            weights = [max(2, len(word.strip('.,!?')))**0.5 for word in words]
            unit = (span-min(0.35, span*0.09))/sum(weights)
            times = tuple(start + unit*sum(weights[:j]) for j in range(len(words)))
        for at, text in groups(words):
            if end > start and times[at] >= end:
                break
            cues.append(Cue(times[at], text, times[at:at+len(text.split())]))
        if not line.times and end - (start+span) > 5.5:
            cues.append(Cue(start + max(3.0, span + 1.2), ''))
    return cues

def width(s):
    return sum(0 if unicodedata.combining(c) else 1+(unicodedata.east_asian_width(c) in 'WF') for c in s)

# Each pair of hex digits describes one pixel row. Capitals are seven
# pixels tall. Lowercase letters share the baseline with two pixels below.
LETTERS = {
    'A':'0e11111f111111', 'B':'1e11111e11111e', 'C':'0f10101010100f',
    'D':'1e11111111111e', 'E':'1f10101e10101f', 'F':'1f10101e101010',
    'G':'0f10101711110f', 'H':'1111111f111111', 'I':'07020202020207',
    'J':'0701010101110e', 'K':'11121418141211', 'L':'1010101010101f',
    'M':'111b1515111111', 'N':'11191915131311', 'O':'0e11111111110e',
    'P':'1e11111e101010', 'Q':'0e11111115120d', 'R':'1e11111e141211',
    'S':'0f10100e01011e', 'T':'1f040404040404', 'U':'1111111111110e',
    'V':'11111111110a04', 'W':'1111111515150a', 'X':'11110a040a1111',
    'Y':'11110a04040404', 'Z':'1f01020408101f',
    'a':'00000e010f110f', 'b':'10101e1111111e', 'c':'00000708080807',
    'd':'01010f1111110f', 'e':'00000e111f100e', 'f':'0304040e040404',
    'g':'00000f1111110f010e', 'h':'10101e11111111', 'i':'01000101010101',
    'j':'010003010101010106', 'k':'0808090a0c0a09', 'l':'06020202020201',
    'm':'00007649494949', 'n':'00001e11111111', 'o':'00000e1111110e',
    'p':'00001e1111111e1010', 'q':'00000f1111110f0101', 'r':'00000b0c080808',
    's':'0000070806010e', 't':'04040e04040403', 'u':'0000111111110f',
    'v':'00001111110a04', 'w':'0000111115150a', 'x':'0000110a040a11',
    'y':'0000111111110f010e', 'z':'00000f0102040f',
    '0':'0e11131519110e', '1':'02060202020207', '2':'0e11010204081f',
    '3':'1e01010e01011e', '4':'02060a121f0202', '5':'1f10101e01011e',
    '6':'0e10101e11110e', '7':'1f010204080808', '8':'0e11110e11110e',
    '9':'0e11110f01010e', "'":'010101', '"':'050505', '.':'00000000000001',
    ',':'000000000000010102', '!':'01010101010001', '?':'0e110102040004',
    '-':'0000000f', ':':'000001000001', ';':'000001000000010102',
    '(':'01020202020201', ')':'02010101010102', '/':'01010204081010',
    '&':'0c12120c15120d', '+':'000004041f0404',
}

@lru_cache(maxsize=128)
def letter(char):
    pixels = bytes.fromhex(LETTERS[char]).ljust(10, b'\0')
    size = max(pixels).bit_length()
    return tuple(''.join(' ▀▄█'[((a >> bit) & 1) + 2*((b >> bit) & 1)]
                         for bit in reversed(range(size)))
                 for a,b in zip(pixels[::2], pixels[1::2]))

@lru_cache(maxsize=512)
def glyph(word):
    plain = word.replace("’", "'").replace('…', '...').replace('—', '-')
    if len(plain) > 80 or any(c not in LETTERS for c in plain):
        return ()
    return tuple(' '.join(row) for row in zip(*(letter(c) for c in plain)))

@lru_cache(maxsize=256)
def layout(text, cols, height, plain=False):
    """Return (x, y, word index, rows) with a shared baseline per row of words."""
    words = text.split()
    limit = max(1, cols - min(8, cols//10))
    styles = [(False, 1)] if plain else [(True, 4), (False, 1)]
    for font, gap in styles:
        blocks = [glyph(w) if font else (w,) for w in words]
        if not all(blocks):
            continue
        sizes = [width(block[0]) for block in blocks]
        if max(sizes) > limit and font:
            continue
        if max(sizes) > limit:
            # Wrap unusually long words without discarding their final letters.
            split = []
            for i, word in enumerate(words):
                part = ''
                for char in word:
                    if part and width(part + char) > limit:
                        split.append((i, part))
                        part = ''
                    part += char
                split.append((i, part))
            return [(max(0, (cols-width(part))//2), (height-len(split))//2+j, i, (part,))
                    for j,(i,part) in enumerate(split)]
        rows = [[]]
        used = 0
        for i, size in enumerate(sizes):
            if used and used + gap + size > limit:
                rows.append([])
                used = 0
            rows[-1].append(i)
            used += size + (gap if used else 0)
        line_height = max(map(len, blocks))
        leading = 1 if font else 0
        total = line_height * len(rows) + leading * (len(rows)-1)
        if font and (total > height or len(rows)>2):
            continue
        y = (height-total)//2
        result = []
        for row in rows:
            x = (cols-sum(sizes[i] for i in row)-gap*(len(row)-1))//2
            for i in row:
                result.append((x, y, i, blocks[i]))
                x += sizes[i]+gap
            y += line_height + leading
        return result
    return []

def draw(win, cue, active, *, plain=False):
    h, w = win.getmaxyx()
    win.erase()
    if cue and cue.text:
        for x, y, index, block in layout(cue.text, w, h, plain):
            bottom = max((j for j,r in enumerate(block) if r.strip()), default=0)
            for j, row in enumerate(block):
                if not row.strip() or not 0 <= y+j < h:
                    continue
                if active == index:
                    pair = 4 if j < bottom or bottom == 0 else 2
                elif bottom == 0:
                    pair = 1
                elif j == bottom:
                    pair = 3
                else:
                    pair = 2 if j == 0 else 1
                try:
                    win.addstr(y+j, x, row.rstrip(), curses.color_pair(pair) | curses.A_BOLD)
                except curses.error:
                    pass
    win.refresh()

def frame(lines, position, highlight):
    index = bisect_right(lines, position, key=lambda cue: cue.start) - 1
    if index < 0:
        return None, -1
    cue = lines[index]
    active = bisect_right(cue.times, position)-1 if highlight and len(cue.times)>1 else -1
    return cue, active

def monitor(samples, stop):
    while not stop.is_set():
        before = time.monotonic()
        track, pos, state = playback()
        samples.put((track, pos, state, (before+time.monotonic())/2))
        stop.wait(0.22 if track else 1)

def main(win, demo, highlight, plain=False):
    try:
        curses.curs_set(0)
        curses.use_default_colors()
        palette = (218, 224, 183, 223) if curses.COLORS >= 256 else (
            curses.COLOR_MAGENTA, curses.COLOR_WHITE, curses.COLOR_MAGENTA, curses.COLOR_YELLOW)
        for pair, color in enumerate(palette, 1):
            curses.init_pair(pair, color, -1)
    except curses.error:
        pass
    curses.set_escdelay(40)
    win.timeout(25)
    samples, results = queue.Queue(), queue.Queue()
    stop = threading.Event()
    if not demo:
        threading.Thread(target=monitor, args=(samples,stop), daemon=True).start()
    track = last = None
    lines = []
    start = sample = time.monotonic()
    pos = offset = token = 0
    retry = None
    state = ''
    try:
        while True:
            now = time.monotonic()
            if demo:
                samples.put((Track('Plyrics demo','Night Train','',24),(now-start)%24,'Playing',now))
            while not samples.empty():
                new, pos, state, sample = samples.get()
                if new != track:
                    track = new
                    token += 1
                    lines = []
                    offset = saved_offset(track) if track and not demo else 0
                    retry = now if track else None
            if retry is not None and now >= retry:
                retry = None
                token += 1
                if demo:
                    lines = phrases(parse(DEMO), track.duration)
                else:
                    threading.Thread(target=fetch,args=(track,results,token),daemon=True).start()
            while not results.empty():
                generation, cues, failed = results.get()
                if generation == token:
                    if failed:
                        retry = now + 12
                    else:
                        lines = cues
            elapsed = time.monotonic()-sample if state == 'Playing' else 0
            position = pos + elapsed + offset + (0 if demo else 0.2)
            cue, active = frame(lines, position, highlight)
            current = (cue, active, win.getmaxyx(), plain)
            if current != last:
                draw(win, cue, active, plain=plain)
                last = current
            key = win.getch()
            if key in (ord('q'),27):
                return
            if key == ord('t'):
                plain = not plain
            if key == ord('h'):
                highlight = not highlight
            if track and key in (curses.KEY_RIGHT, ord('+'), curses.KEY_LEFT, ord('-'), ord('0')):
                step = 0.1 if key in (curses.KEY_RIGHT, ord('+')) else -0.1
                offset = 0 if key == ord('0') else max(-30, min(30, round(offset + step, 1)))
                if not demo:
                    save_offset(track, offset)
            if track and key == ord('r'):
                retry = 0
    finally:
        stop.set()

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__,
        epilog='t toggles the font, h toggles word highlights, ←/→ adjust timing, 0 resets, r retries, q quits.')
    parser.add_argument('--demo', action='store_true', help='run a looping offline preview')
    parser.add_argument('--no-highlight', action='store_true', help='keep the original pastel colors on every word')
    parser.add_argument('--plain', action='store_true', help='use the regular terminal font')
    args = parser.parse_args()
    try:
        curses.wrapper(main, args.demo, not args.no_highlight, args.plain)
    except KeyboardInterrupt:
        pass
