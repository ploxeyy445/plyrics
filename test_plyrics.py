import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
import plyrics as p

class Tests(unittest.TestCase):
    def test_timestamps(self):
        self.assertEqual(p.parse('[offset:100]\n[00:03.10][00:00.1]hey\n[00:01.10]'),
                         [p.Cue(0,'hey'),p.Cue(1,''),p.Cue(3,'hey')])

    def test_playback(self):
        with patch.object(p.subprocess,'run') as run:
            for pos,state in [(10,'Playing'),(10,'Paused'),(2,'Playing')]:
                run.return_value = Mock(returncode=0,stdout=f'A\x1fT\x1fB\x1f24000000\x1f{pos*1000000}\x1f{state}\n')
                self.assertEqual(p.playback(),(p.Track('A','T','B',24),pos,state))

    def test_display(self):
        for cols, height in [(80,24), (48,18), (24,6), (12,3)]:
            blocks = p.layout('Neon skies', cols, height)
            self.assertEqual([block[2] for block in blocks], [0,1])
            for x,y,_,rows in blocks:
                self.assertTrue(0 <= y <= height-len(rows))
                self.assertTrue(all(0 <= x <= cols-p.width(r) for r in rows))
        self.assertEqual(p.layout('夜空',64,12), [(30,5,0,('夜空',))])

    def test_cache(self):
        with tempfile.TemporaryDirectory() as d, patch.object(p,'CACHE',Path(d)), patch.object(p,'LEGACY',Path(d)), patch.object(p,'api') as api:
            t = p.Track('A','T','B',24)
            api.side_effect = [None,[dict(trackName='T',duration=24,syncedLyrics='[00:01]hey')]]
            self.assertEqual(p.lookup(t),([p.Cue(1,'hey')],'LRCLIB'))
            self.assertEqual(p.lookup(t),([p.Cue(1,'hey')],'Local'))
            self.assertEqual(api.call_count,2)

    @patch.object(p.curses, 'color_pair', return_value=0)
    def test_lyrics_only(self, color):
        win = Mock()
        win.getmaxyx.return_value = (24, 80)
        lines = p.parse('[00:01]夜空\n[00:02]\n[00:03]朝')
        for pos in (0, 2):
            p.draw(win, *p.frame(lines, pos, True))
            win.addstr.assert_not_called()
        p.draw(win, *p.frame(lines, 1, True))
        win.addstr.assert_called_once_with(11, 38, '夜空', p.curses.A_BOLD)

    def test_phrases(self):
        lines = [(1, 'one two six ten'), (3, ''), (4, 'a b c d e f g')]
        cues = [(c.start,c.text) for c in p.phrases([p.Cue(*line) for line in lines], 8)]
        self.assertEqual([text for _, text in cues[:3]], ['one two', 'six ten', ''])
        self.assertAlmostEqual(cues[1][0], 1.91)
        self.assertEqual((cues[0][0], cues[2][0]), (1, 3))
        self.assertEqual([s for _,s in cues[3:]], ['a b c','d e','f g'])
        self.assertEqual(cues, sorted(cues))
        self.assertLess(cues[-1][0], 8)

    def test_punctuation(self):
        self.assertEqual(p.phrases([p.Cue(0, 'Hold on, here we go')], 0)[0].text, 'Hold on,')

    def test_word_times(self):
        lines = p.parse('[00:01]<00:01>one <00:01.1>two <00:01.3>three <00:02>four<00:04>')
        self.assertEqual(p.phrases(lines, 10), [p.Cue(1, 'one two',(1,1.1)), p.Cue(1.3, 'three four',(1.3,2)), p.Cue(4,'')])

    def test_long_rest(self):
        lines = [(0, 'one two six ten'), (1, 'one two six ten'), (2, 'one two six ten'), (16, '')]
        cues = [(c.start,c.text) for c in p.phrases([p.Cue(*line) for line in lines], 20)]
        self.assertLess(cues[-3][0], 2.6)
        self.assertEqual(cues[-2][1], "")
        self.assertEqual(cues[-1], (16, ''))

    def test_song_offset(self):
        with tempfile.TemporaryDirectory() as d, patch.object(p, 'CACHE', Path(d)):
            t = p.Track('A','T','B',24)
            p.save_offset(t, .4)
            self.assertEqual(p.saved_offset(t), .4)
            self.assertEqual(p.saved_offset(p.Track('A','Z','B',24)), 0)

    def test_seek_and_highlight(self):
        cues = p.phrases(p.parse('[00:01]on <00:01.45>my <00:02>way<00:04>'), 10)
        for pos, active in [(1,0), (2.5,2), (1.45,1), (1.4,0)]:
            self.assertEqual(p.frame(cues,pos,True), (cues[0],active))
        self.assertEqual(p.frame(cues,2,False), (cues[0],-1))
        self.assertEqual(p.frame(cues,4,True)[0].text, '')

    def test_repeated_word_stamps(self):
        cues = p.parse('[00:01][00:11]blue <00:01.4>sky')
        self.assertEqual(cues[1].times, (11,11.4))

    def test_blank_marker_does_not_hide_lyric(self):
        self.assertEqual(p.parse('[00:01]hello\n[00:01]'), [p.Cue(1, 'hello')])

    def test_grouping(self):
        self.assertEqual(list(p.groups('walk into the quiet night'.split())),
                         [(0, 'walk into'), (2, 'the quiet night')])

    def test_repaint(self):
        win = Mock()
        win.getmaxyx.return_value = (24,80)
        win.getch.side_effect = [-1, ord('h'), ord('q')]
        with patch.object(p, 'draw') as paint, patch.object(p.curses, 'curs_set'), \
             patch.object(p.curses, 'use_default_colors', side_effect=p.curses.error), \
             patch.object(p.curses, 'set_escdelay'):
            p.main(win, True, True)
        self.assertEqual(paint.call_count, 2)
        self.assertEqual([call.args[2] for call in paint.call_args_list], [0, -1])

    def test_short_final_lyric(self):
        cues = p.phrases([p.Cue(10,'夕日')],20)
        self.assertEqual(p.frame(cues,12.2,True)[0].text,'夕日')
        self.assertEqual(p.frame(cues,16,True)[0].text,'')

    def test_letter_shapes(self):
        self.assertEqual(len({p.letter(c) for c in 'Il1iO0'}), 6)
        for c in p.LETTERS:
            rows = p.letter(c)
            self.assertEqual(len(rows), 5)
            self.assertTrue(''.join(rows).strip())
            self.assertTrue(all(len(r) == len(rows[0]) for r in rows))

    def test_plain_toggle_layout(self):
        self.assertEqual(p.layout('Hello', 80, 24, True)[0][3], ('Hello',))
        self.assertEqual(len(p.layout('Hello', 80, 24)[0][3]), 5)
