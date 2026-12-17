"use client";

// "Ira", an original guide character drawn in SVG. Moods: idle (blinks, eyes follow the pointer), happy (smiles and
// waves), thinking (looks up, dots), worried (a person is needed), angry (something went wrong: brows down, red cheeks,
// a shake). Motion respects prefers-reduced-motion.
import { useEffect, useRef, useState } from "react";

export type Mood = "idle" | "happy" | "thinking" | "worried" | "angry";

const SKIN = "#f1c7a6", HAIR = "#2b1d16", TOP = "#1f6f6a", INK = "#2a1a14";

export default function Avatar({ mood = "idle", size = 120, label }: { mood?: Mood; size?: number; label?: string }) {
  const ref = useRef<SVGSVGElement>(null);
  const [look, setLook] = useState({ x: 0, y: 0 });
  const [blink, setBlink] = useState(false);

  useEffect(() => {
    const move = (e: PointerEvent) => {
      const r = ref.current?.getBoundingClientRect();
      if (!r) return;
      const dx = e.clientX - (r.left + r.width / 2), dy = e.clientY - (r.top + r.height * 0.42);
      const d = Math.hypot(dx, dy) || 1;
      setLook({ x: (dx / d) * Math.min(3, d / 60), y: (dy / d) * Math.min(2.2, d / 60) });
    };
    window.addEventListener("pointermove", move);
    let t: ReturnType<typeof setTimeout>;
    const loop = () => { setBlink(true); setTimeout(() => setBlink(false), 140); t = setTimeout(loop, 2600 + Math.random() * 2600); };
    t = setTimeout(loop, 1800);
    return () => { window.removeEventListener("pointermove", move); clearTimeout(t); };
  }, []);

  const eye = mood === "thinking" ? { x: 2, y: -2.5 } : look;
  const angry = mood === "angry", happy = mood === "happy", worried = mood === "worried";
  const mouth = happy ? "M50 74 Q60 85 70 74 Q60 80 50 74Z"
    : angry ? "M51 79 Q60 72 69 79"
    : worried ? "M52 78 Q60 74 68 78"
    : mood === "thinking" ? "M55 77 Q60 77 65 76"
    : "M52 75 Q60 81 68 75";
  const browL = angry ? "M41 50 L53 55" : worried ? "M41 53 L53 49" : "M41 51 Q47 48 53 51";
  const browR = angry ? "M79 50 L67 55" : worried ? "M79 53 L67 49" : "M67 51 Q73 48 79 51";
  const said = label ?? { idle: "Ira is ready", happy: "Ira is pleased", thinking: "Ira is working", worried: "Ira needs a person", angry: "Ira found a problem" }[mood];

  return (
    <svg ref={ref} viewBox="0 0 120 130" width={size} height={size * 130 / 120} role="img" aria-label={said}
         className={`ira ira-${mood}`} style={{ overflow: "visible" }}>
      <style>{`
        .ira .body{transform-origin:60px 120px;animation:ira-breathe 4s ease-in-out infinite}
        .ira-angry .head{animation:ira-shake .45s ease-in-out 3}
        .ira-happy .wave{animation:ira-wave .9s ease-in-out infinite;transform-origin:96px 104px}
        .ira-thinking .dots circle{animation:ira-dot 1.2s ease-in-out infinite}
        .ira-thinking .dots circle:nth-child(2){animation-delay:.2s}.ira-thinking .dots circle:nth-child(3){animation-delay:.4s}
        .ira .eye{transition:transform .12s ease-out}
        @keyframes ira-breathe{50%{transform:scaleY(1.015)}}
        @keyframes ira-shake{25%{transform:translateX(-2.5px)}75%{transform:translateX(2.5px)}}
        @keyframes ira-wave{0%,100%{transform:rotate(-8deg)}50%{transform:rotate(22deg)}}
        @keyframes ira-dot{0%,100%{opacity:.25}50%{opacity:1}}
        @media (prefers-reduced-motion: reduce){.ira *{animation:none!important;transition:none!important}}
      `}</style>
      <g className="body">
        {/* hair behind */}
        <path d="M28 62 Q26 26 60 22 Q94 26 92 62 L95 100 Q84 92 80 74 L40 74 Q36 92 25 100Z" fill={HAIR} />
        {/* shoulders and top */}
        <path d="M24 130 Q26 104 46 99 L74 99 Q94 104 96 130Z" fill={TOP} />
        <path d="M52 99 L60 108 L68 99" fill="none" stroke="#fff" strokeOpacity=".5" strokeWidth="2" />
        <rect x="53" y="88" width="14" height="13" rx="5" fill={SKIN} />
        {/* waving hand */}
        <g className="wave" style={{ opacity: happy ? 1 : 0 }}>
          <path d="M90 118 Q97 106 98 96" stroke={TOP} strokeWidth="9" strokeLinecap="round" fill="none" />
          <circle cx="99" cy="90" r="7" fill={SKIN} />
          <path d="M95 84 v-5 M99 83 v-6 M103 84 v-5" stroke={SKIN} strokeWidth="3" strokeLinecap="round" />
        </g>
        <g className="head">
          <ellipse cx="60" cy="58" rx="27" ry="31" fill={SKIN} />
          {/* fringe */}
          <path d="M33 54 Q36 28 60 27 Q84 28 87 54 Q76 38 62 36 Q50 44 33 54Z" fill={HAIR} />
          <circle cx="60" cy="22" r="9" fill={HAIR} />
          <circle cx="33" cy="62" r="2.2" fill="#e8b04b" /><circle cx="87" cy="62" r="2.2" fill="#e8b04b" />
          {/* brows */}
          <path d={browL} stroke={INK} strokeWidth="2.4" strokeLinecap="round" fill="none" />
          <path d={browR} stroke={INK} strokeWidth="2.4" strokeLinecap="round" fill="none" />
          {/* eyes */}
          {[47, 73].map((cx) => (
            <g key={cx}>
              <ellipse cx={cx} cy="61" rx="5.2" ry={blink ? 0.6 : happy ? 3.6 : 5} fill="#fff" />
              {!blink && (
                <g className="eye" style={{ transform: `translate(${eye.x}px, ${eye.y}px)` }}>
                  <circle cx={cx} cy="61.5" r="2.9" fill={INK} />
                  <circle cx={cx + 1} cy="60.4" r=".9" fill="#fff" />
                </g>
              )}
            </g>
          ))}
          <path d="M59 66 Q60 70 62 69" stroke="#c98d6d" strokeWidth="1.4" fill="none" strokeLinecap="round" />
          {/* cheeks */}
          <ellipse cx="42" cy="71" rx="5" ry="3" fill={angry ? "#e4572e" : "#f29e8e"} opacity={angry ? 0.75 : happy ? 0.6 : 0.3} />
          <ellipse cx="78" cy="71" rx="5" ry="3" fill={angry ? "#e4572e" : "#f29e8e"} opacity={angry ? 0.75 : happy ? 0.6 : 0.3} />
          <path d={mouth} stroke="#9c3d32" strokeWidth="2.2" strokeLinecap="round" fill={happy ? "#9c3d32" : "none"} />
          {angry && <path d="M86 36 l6 -6 M90 40 l8 -2 M84 32 l2 -8" stroke="#e4572e" strokeWidth="2.4" strokeLinecap="round" />}
          {worried && <path d="M88 48 q3 6 0 9 q-3 -3 0 -9z" fill="#7cc4e8" />}
        </g>
        {mood === "thinking" && (
          <g className="dots" fill={TOP}><circle cx="94" cy="30" r="2.6" /><circle cx="102" cy="24" r="3.2" /><circle cx="111" cy="16" r="3.8" /></g>
        )}
      </g>
    </svg>
  );
}
