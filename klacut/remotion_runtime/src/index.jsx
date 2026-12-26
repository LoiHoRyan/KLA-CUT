import React, {useEffect, useState} from 'react';
import {AbsoluteFill, Composition, Easing, Img, interpolate, registerRoot, spring, staticFile, useCurrentFrame,
  useDelayRender, useVideoConfig} from 'remotion';

const defaults = {template: 'title', title: 'Câu chuyện của bạn', subtitle: 'Tạo cùng KLACUT',
  accent: '#D4FF3A', background: '#101214', width: 1080, height: 1920, fps: 30, duration: 3,
  fontFamily: 'Arial', fontFiles: [], priceImage: null};

const Card = ({template, title, subtitle, accent, background, fontFamily, fontFiles, priceImage, motion,
  look = 'classic', textColor, placement = {}, referenceImage}) => {
  const {delayRender, continueRender, cancelRender} = useDelayRender();
  const [fontHandle] = useState(() => fontFiles.length ? delayRender('Loading card font') : null);
  useEffect(() => {
    if (fontHandle === null) return;
    Promise.all(fontFiles.map(async ({file, weight}) => {
      const face = new FontFace('KlacutCardFont', `url(${JSON.stringify(staticFile(file))})`, {weight: String(weight)});
      document.fonts.add(await face.load());
    })).then(() => continueRender(fontHandle)).catch(cancelRender);
  }, [fontFiles, fontHandle, continueRender, cancelRender]);

  const frame = useCurrentFrame();
  const {fps, width, height, durationInFrames} = useVideoConfig();
  const clamp = {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'};
  const enter = motion
    ? (motion.enterFrames ? interpolate(frame, [0, motion.enterFrames], [0, 1],
      {...clamp, easing: Easing.out(Easing.cubic)}) : 1)
    : spring({frame, fps, config: {damping: 18, stiffness: 110}});
  const opacity = motion ? 1 : enter * interpolate(frame, [durationInFrames - 10, durationInFrames - 1],
    [1, 0], clamp);
  const scale = width / 1080;
  const [offsetX, offsetY] = motion ? {
    left: [-width, 0], right: [width, 0], top: [0, -height], bottom: [0, height],
  }[motion.direction] : [0, 65 * scale];
  const [cameraX, cameraY, cameraZoom] = {
    in: [0, 0, -0.15], out: [0, 0, 0.15],
    panL: [width * 0.10, 0, 0], panR: [-width * 0.10, 0, 0],
    up: [0, height * 0.08, 0], down: [0, -height * 0.08, 0],
  }[motion?.camera] ?? [0, 0, 0];
  const remaining = 1 - enter;
  const {position_x = 50, position_y = 50, scale_percent = 100, rotation = 0,
    title_size = 0, subtitle_size = 0} = placement;
  const x = (position_x / 100 - 0.5) * width + remaining * cameraX;
  const y = (position_y / 100 - 0.5) * height + remaining * cameraY;
  const entranceTransform = `translate(${remaining * offsetX}px, ${remaining * offsetY}px)`;
  const placementTransform = `rotate(${rotation}deg) scale(${scale_percent / 100})`;
  const headline = textColor ?? (template === 'price' ? accent : 'white');
  const treatment = {
    neon: {position: 'relative', textAlign: 'center', padding: `${36 * scale}px ${22 * scale}px`},
    sale: {border: `${3 * scale}px solid ${accent}`, borderRadius: 26 * scale, padding: 30 * scale},
    editorial: {borderTop: `${2 * scale}px solid ${accent}`, borderBottom: `${2 * scale}px solid ${accent}`,
      paddingBlock: 30 * scale},
    reference: {borderLeft: `${5 * scale}px solid ${accent}`, padding: 26 * scale},
  }[look];
  const family = [fontFiles.length && 'KlacutCardFont', JSON.stringify(fontFamily), 'Arial', 'sans-serif']
    .filter(Boolean).join(', ');
  return <AbsoluteFill style={{backgroundColor: background, color: 'white', justifyContent: 'center',
    padding: referenceImage ? 0 : 85 * scale, fontFamily: family, overflow: 'hidden'}}>
    <div style={{transform: `translate(${x}px, ${y}px) scale(${1 + remaining * cameraZoom})`}}>
    <div style={{...treatment, opacity, transform: `${entranceTransform} ${placementTransform}`}}>
      {referenceImage ? <Img src={staticFile('reference.png')} style={{display: 'block', width, height, objectFit: 'contain'}} /> : <>
      {look === 'neon' ? ['start', 'end'].map((corner) => {
        const start = corner === 'start';
        return <div key={corner} style={{position: 'absolute', width: 70 * scale, height: 35 * scale,
          [start ? 'top' : 'bottom']: 0, [start ? 'left' : 'right']: 0,
          borderTop: start ? `2px solid ${accent}` : undefined,
          borderLeft: start ? `2px solid ${accent}` : undefined,
          borderBottom: start ? undefined : `2px solid ${accent}`,
          borderRight: start ? undefined : `2px solid ${accent}`,
          transform: 'skewX(-20deg)', filter: `drop-shadow(0 0 ${6 * scale}px ${accent})`}} />;
      }) : <div style={{height: 7 * scale, width: 100 * scale, backgroundColor: accent, marginBottom: 35 * scale}} />}
      {template === 'price' && priceImage ?
        <Img src={staticFile(priceImage.file)} alt={title}
          style={{display: 'block', width: priceImage.width, maxWidth: '100%', height: 'auto',
            marginInline: look === 'neon' ? 'auto' : undefined}} /> :
        <div style={{fontSize: (title_size || (template === 'price' ? 125 : 88)) * scale, fontWeight: 800,
        color: headline, fontStyle: look === 'neon' ? 'italic' : undefined,
        textShadow: look === 'neon' ? `0 0 ${20 * scale}px ${accent}a0` : undefined, lineHeight: 1.12,
        whiteSpace: 'pre-wrap', overflowWrap: 'anywhere'}}>{title}</div>}
      {(!motion || subtitle?.trim()) && <div style={{marginTop: 22 * scale, fontSize: (subtitle_size || 42) * scale,
        color: textColor ?? '#CDD0D3', opacity: textColor ? 0.88 : 1, lineHeight: 1.5, whiteSpace: 'pre-wrap',
        overflowWrap: 'anywhere', ...(look === 'neon' ? {
          display: 'inline-block', maxWidth: '100%', fontStyle: 'italic', fontWeight: 700,
          padding: `${4 * scale}px ${38 * scale}px`, clipPath: 'polygon(4% 0,100% 0,96% 100%,0 100%)',
          background: `linear-gradient(115deg, ${accent}, #092b61)`,
        } : {marginTop: 35 * scale})}}>{subtitle}</div>}
      {template === 'explainer' && <div style={{height: 3 * scale, backgroundColor: accent,
        marginTop: 45 * scale, width: `${motion ? enter * 100 : Math.min(100, frame / fps * 65)}%`}} />}
      </>}
    </div>
    </div>
  </AbsoluteFill>;
};

const Root = () => <Composition id="KlacutCard" component={Card} width={1080} height={1920}
  fps={30} durationInFrames={90} defaultProps={defaults}
  calculateMetadata={({props}) => ({width: props.width, height: props.height, fps: props.fps,
    durationInFrames: Math.max(1, Math.round(props.duration * props.fps))})} />;
registerRoot(Root);
