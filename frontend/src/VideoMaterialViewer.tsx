import {useEffect, useLayoutEffect, useRef, useState, type RefObject, type VideoHTMLAttributes} from 'react';
import {Modal, ErrorBox} from './ui';
import {t} from './i18n';
import {materialViewChecks} from './materialViewChecks';
import type {Material} from './types';

function releaseVideo(video: HTMLVideoElement | null) {
  if (!video) return;
  video.pause();
  video.removeAttribute('src');
  video.load();
}

export default function VideoMaterialViewer({item, onClose, onUnavailable}: {item: Material; onClose: () => void; onUnavailable?: () => void}) {
  return <Modal title={item.title} onClose={onClose} className="material-video-viewer" showLanguagePicker={false}>
    <MaterialVideo item={item} onUnavailable={onUnavailable} />
  </Modal>;
}

export function MaterialVideo({item, onUnavailable, player, events}: {
  item: Material; onUnavailable?: () => void; player?:RefObject<HTMLVideoElement | null>;
  events?:Pick<VideoHTMLAttributes<HTMLVideoElement>,'onLoadedMetadata'|'onSeeking'|'onPlay'|'onPause'|'onTimeUpdate'|'onEnded'|'controls'>;
}) {
  const [ready, setReady] = useState(false), [error, setError] = useState('');
  const local = useRef<HTMLVideoElement | null>(null), unavailable = useRef(onUnavailable);
  const video = player ?? local;
  const checks = useRef<ReturnType<typeof materialViewChecks> | undefined>(undefined);
  unavailable.current = onUnavailable;
  // The element is released by the removal and by the two cleanups, never by its ref: in development React detaches
  // and attaches a new element's ref once more, which would strip the address from a player that stays on the page.
  useLayoutEffect(() => () => releaseVideo(video.current), []);
  useEffect(() => {
    let active = true;
    setReady(false); setError('');
    const current = materialViewChecks(item.view_status_url, {
      remove(message) { releaseVideo(video.current); setReady(false); setError(message); },
      message: setError, unavailable: () => unavailable.current?.(),
    });
    checks.current = current;
    void current.check(true).then(answer => {
      if (active && answer === 'confirmed') { setReady(true); current.start(); }
    });
    return () => { active = false; current.dispose(); releaseVideo(video.current); };
  }, [item.stream_url, item.view_status_url]);
  const viewOnly = !item.download_url;
  return <>
    <ErrorBox message={error}/>
    {!ready && !error && <p role="status">{t('Loading…')}</p>}
    {ready && <>
      <video ref={video} controls {...events} playsInline preload="metadata" src={item.stream_url}
        controlsList={viewOnly ? 'nodownload noremoteplayback' : undefined}
        disablePictureInPicture={viewOnly} disableRemotePlayback={viewOnly}
        onContextMenu={viewOnly ? event => event.preventDefault() : undefined}
        onError={() => { setError(t('The video could not be played.')); void checks.current?.check(); }}/>
      {item.download_url && <a href={item.download_url}>{t('Download')}</a>}
    </>}
  </>;
}
