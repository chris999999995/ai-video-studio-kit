import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from capeng.adapters import ffmpeg as ffm
from capeng.plugins.video import _frame_filter
from capeng.plugins.l2 import media,timeline
from capeng.plugins.l2.cache import Cache
from capeng.core.util import CmdError

class Regression(unittest.TestCase):
    def test_display_dimensions(self):
        for deg in (-90, 90, 270, 180, 0, None):
            v = dict(codec_type='video',width=1920,height=1080)
            if deg is None:
                v['tags']={'rotate':'90'}
            else:
                v['side_data_list']=[{'rotation':deg}]
            result=SimpleNamespace(stdout=json.dumps({'streams':[v]}))
            with patch.object(ffm,'bins',return_value=('ffmpeg','ffprobe')),patch.object(ffm,'sh',return_value=result):
                info=ffm.probe(None,Path('test.mov'))
            portrait=deg not in (0,180)
            self.assertEqual(info['width'],1080 if portrait else 1920)
            self.assertEqual(_frame_filter(info,1080,1920,'auto')[0],'cover' if portrait else 'blur')

    def test_caption_follows_edit(self):
        src=Path(__file__).resolve().parents[1]/'samples/l2-truck-yard.json'
        data=json.loads(src.read_text())
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            (folder/'input.mov').touch()
            for shot in data['shots']:shot['src']='input.mov'
            t=folder/'case.json'
            for lang,voice in [('en','af_heart'),('es','ef_dora'),('fr','ff_siwis')]:
                opts={lang:dict(lang=voice[0],voice=voice)}
                row=data['locales'][lang]['vo'][-1]
                row['text']='This is the updated copy.'
                t.write_text(json.dumps(data))
                plan=timeline.read(t,folder,opts,lang)
                self.assertEqual(plan['vo'][row['id']]['caption'],row['text'])
                self.assertIn(data['vars']['fob'],plan['vo']['price']['caption'])
                row['caption']='An intentionally different line.'
                t.write_text(json.dumps(data))
                self.assertIn(row['id'],timeline.read(t,folder,opts,lang)['custom_captions'])

    def test_corrupt_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache=Cache(Path(tmp),'test',[])
            def build():
                return cache.get('base','01',['input'],'.mov',lambda p:p.write_bytes(b'good'))
            item=build()
            self.assertEqual(build()['status'],'hit')
            for bad in (b'',b'evil'):
                Path(item['path']).write_bytes(bad)
                self.assertEqual(build()['status'],'rebuilt')
                self.assertEqual(Path(item['path']).read_bytes(),b'good')

    def test_single_subtitle_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)/'out.mp4'
            cues=[dict(start=i,end=i+1,caption=s) for i,s in enumerate(['甲','乙'])]
            with patch.object(ffm,'run') as run:
                media.compose(None,dest,{'path':'base.mov'},[],cues)
            graph=run.call_args.args[1]
            self.assertEqual(graph[graph.index('-filter_complex')+1].count('subtitles='),1)
            self.assertIn('乙',(Path(tmp)/'captions.srt').read_text())
