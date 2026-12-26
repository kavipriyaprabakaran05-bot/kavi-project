import React from 'react';

const PARTICLES = [
  { left: '8%', size: 3, delay: '0s', duration: '14s' },
  { left: '19%', size: 2, delay: '3s', duration: '18s' },
  { left: '31%', size: 4, delay: '1.5s', duration: '16s' },
  { left: '46%', size: 2, delay: '5s', duration: '20s' },
  { left: '61%', size: 3, delay: '2s', duration: '15s' },
  { left: '74%', size: 2, delay: '4s', duration: '17s' },
  { left: '86%', size: 4, delay: '0.8s', duration: '19s' },
  { left: '93%', size: 2, delay: '6s', duration: '13s' },
];

export default function StadiumBackdrop() {
  return (
    <div className="kb-stadium-bg" aria-hidden="true">
      {/* Soft volumetric floodlight cones */}
      <div className="kb-floodlight kb-floodlight--left" />
      <div className="kb-floodlight kb-floodlight--right" />

      {/* Subtle night stadium oval contour */}
      <svg
        className="kb-stadium-oval"
        viewBox="0 0 1200 600"
        preserveAspectRatio="xMidYMid slice"
      >
        <defs>
          <linearGradient id="kbOvalStroke" x1="0%" y1="0%" x2="100%" y2="0%">
            <stop offset="0%" stopColor="#2fd396" stopOpacity="0" />
            <stop offset="30%" stopColor="#2fd396" stopOpacity="0.22" />
            <stop offset="50%" stopColor="#38d9f5" stopOpacity="0.32" />
            <stop offset="70%" stopColor="#2fd396" stopOpacity="0.22" />
            <stop offset="100%" stopColor="#2fd396" stopOpacity="0" />
          </linearGradient>
        </defs>
        <ellipse cx="600" cy="310" rx="540" ry="230" fill="none" stroke="url(#kbOvalStroke)" strokeWidth="1.2" />
        <ellipse cx="600" cy="310" rx="390" ry="165" fill="none" stroke="url(#kbOvalStroke)" strokeWidth="0.8" strokeDasharray="6 8" />
        <ellipse cx="600" cy="310" rx="190" ry="78" fill="none" stroke="url(#kbOvalStroke)" strokeWidth="0.8" />
        <rect x="572" y="294" width="56" height="32" rx="4" fill="none" stroke="rgba(52,211,153,0.18)" strokeWidth="1" />
      </svg>

      {/* Perspective 3D cricket pitch horizon grid */}
      <div className="kb-3d-floor-wrap">
        <div className="kb-3d-floor" />
      </div>

      {/* Subtle floating stadium dust / energy particles */}
      <div className="kb-particles">
        {PARTICLES.map((p, idx) => (
          <span
            key={idx}
            className="kb-particle"
            style={{
              left: p.left,
              width: `${p.size}px`,
              height: `${p.size}px`,
              animationDelay: p.delay,
              animationDuration: p.duration,
            }}
          />
        ))}
      </div>
    </div>
  );
}
