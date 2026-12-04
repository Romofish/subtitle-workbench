import { useEffect, useRef, useState } from 'react';
import type { RefObject } from 'react';
import type { Project, Segment } from './types';

// The video clock stays on the original timeline. Overlap stems start at the cue.
export function ListeningTrack({ video, project, cue }: {
  video: RefObject<HTMLVideoElement | null>;
  project: Project;
  cue?: Segment;
}) {
  const audio = useRef<HTMLAudioElement>(null);
  const [choice, setChoice] = useState('original');
  const [error, setError] = useState('');
  const base = '/api/studio/projects/' + project.project_id;
  const vocals = project.track.asr?.studio?.preprocessing === 'vocals';
  const ev = cue?.voice_evidence;
  const stems = !!(ev?.stem || ev?.has_stems) && ev?.start_ms === cue?.start_ms && ev?.end_ms === cue?.end_ms;
  const isStem = stems && (choice === 'A' || choice === 'B');
  const selected = isStem || (choice === 'vocals' && vocals) ? choice : 'original';
  const start = isStem ? ev!.start_ms / 1000 : 0;
  const end = isStem ? ev!.end_ms / 1000 : Infinity;
  const src = isStem ? base+'/voices/'+ev!.start_ms+'/'+ev!.end_ms+'/'+choice :
    selected === 'vocals' ? base+'/vocals' : undefined;

  useEffect(()=>{
    const player = video.current, reference = audio.current;
    if (!player || !reference || !src) return;
    let current = true;
    function failure() {
      if (current) {setChoice('original'); setError('参考音轨未能播放，已切回原声。');}
    }
    function sync() {
      if (!player || !reference) return;
      const t = player.currentTime;
      const useReference = t >= start && t < end && reference.readyState >= 2;
      player.muted = useReference;
      if (!useReference) {reference.pause(); return;}
      const offset = t - start;
      if (Math.abs(offset-reference.currentTime) > .12) reference.currentTime = offset;
      reference.playbackRate = player.playbackRate;
      if (player.paused || player.ended || player.seeking) reference.pause();
      else if (reference.paused) reference.play().catch(e=>{if(e.name!=='AbortError') failure();});
    }
    const events = ['playing','pause','seeked','seeking','timeupdate','ratechange','ended'];
    events.forEach(name=>player.addEventListener(name,sync));
    reference.addEventListener('canplay',sync);
    reference.addEventListener('error',failure);
    sync();
    return ()=>{
      current = false;
      events.forEach(name=>player.removeEventListener(name,sync));
      reference.removeEventListener('canplay',sync);
      reference.removeEventListener('error',failure);
      reference.pause(); player.muted = false;
    };
  },[src,start,end,video,project.media?.media_id]);
  if (!vocals && !stems) return null;
  return <label>试听音轨
    <select aria-label="试听音轨" value={selected} onChange={e=>{setError('');setChoice(e.target.value);}}>
      <option value="original">同版原声</option>
      {vocals && <option value="vocals">去配乐人声</option>}
      {stems && <><option value="A">抢话分轨 A</option><option value="B">抢话分轨 B</option></>}
    </select>
    <audio ref={audio} src={src} preload={src?'auto':'none'} hidden/>
    {error && <small role="status">{error}</small>}
  </label>;
}
