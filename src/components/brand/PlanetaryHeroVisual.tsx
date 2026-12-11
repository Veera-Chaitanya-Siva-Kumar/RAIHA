"use client";

import React from "react";
import { Box, Search, Sparkles, Users } from "lucide-react";

interface PlanetaryHeroVisualProps {
  onActionSelect: (action: "Analyze" | "Search" | "Generate" | "Collaborate") => void;
}

export function PlanetaryHeroVisual({ onActionSelect }: PlanetaryHeroVisualProps) {
  return (
    <div className="relative h-[220px] sm:h-[250px] w-full flex items-center justify-center select-none overflow-visible">
      {/* Subtle monochrome atmospheric glow behind planet */}
      <div
        className="pointer-events-none absolute w-[260px] h-[260px] rounded-full opacity-45 blur-2xl"
        style={{
          background:
            "radial-gradient(circle, rgba(255,255,255,0.16) 0%, rgba(183,189,196,0.05) 45%, transparent 72%)",
        }}
      />

      {/* Orbital rings & luminous micro-nodes SVG */}
      <svg
        viewBox="0 0 420 260"
        className="pointer-events-none absolute inset-0 w-full h-full"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
      >
        <defs>
          <radialGradient id="raiha-orb" cx="35%" cy="28%" r="70%">
            <stop offset="0%" stopColor="#6D747D" stopOpacity="0.85" />
            <stop offset="35%" stopColor="#262B32" stopOpacity="0.95" />
            <stop offset="78%" stopColor="#0C0F13" stopOpacity="1" />
            <stop offset="100%" stopColor="#080A0C" stopOpacity="1" />
          </radialGradient>
          <linearGradient id="orbit-stroke-a" x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#FFFFFF" stopOpacity="0.55" />
            <stop offset="50%" stopColor="#B7BDC4" stopOpacity="0.14" />
            <stop offset="100%" stopColor="#FFFFFF" stopOpacity="0.4" />
          </linearGradient>
          <linearGradient id="orbit-stroke-b" x1="100%" y1="0%" x2="0%" y2="100%">
            <stop offset="0%" stopColor="#FFFFFF" stopOpacity="0.45" />
            <stop offset="60%" stopColor="#858D96" stopOpacity="0.08" />
            <stop offset="100%" stopColor="#FFFFFF" stopOpacity="0.35" />
          </linearGradient>
        </defs>

        {/* Fine starfield specks */}
        <circle cx="52" cy="48" r="1" fill="#FFFFFF" fillOpacity="0.35" />
        <circle cx="88" cy="210" r="1.2" fill="#FFFFFF" fillOpacity="0.28" />
        <circle cx="132" cy="30" r="1.1" fill="#FFFFFF" fillOpacity="0.4" />
        <circle cx="348" cy="36" r="1.3" fill="#FFFFFF" fillOpacity="0.45" />
        <circle cx="372" cy="196" r="1" fill="#FFFFFF" fillOpacity="0.35" />
        <circle cx="164" cy="226" r="1.2" fill="#FFFFFF" fillOpacity="0.3" />
        <circle cx="298" cy="232" r="1" fill="#FFFFFF" fillOpacity="0.25" />

        {/* Outer tilted elliptical orbits */}
        <g transform="rotate(-14 218 130)">
          <ellipse
            cx="218"
            cy="130"
            rx="156"
            ry="58"
            stroke="url(#orbit-stroke-a)"
            strokeWidth="1"
          />
          <circle cx="72" cy="112" r="2.2" fill="#FFFFFF" fillOpacity="0.85" />
          <circle cx="362" cy="148" r="1.8" fill="#FFFFFF" fillOpacity="0.7" />
        </g>

        <g transform="rotate(24 218 130)">
          <ellipse
            cx="218"
            cy="130"
            rx="142"
            ry="50"
            stroke="url(#orbit-stroke-b)"
            strokeWidth="0.9"
          />
          <circle cx="332" cy="96" r="2" fill="#FFFFFF" fillOpacity="0.8" />
          <circle cx="104" cy="164" r="1.6" fill="#FFFFFF" fillOpacity="0.65" />
        </g>

        <g transform="rotate(-38 218 130)">
          <ellipse
            cx="218"
            cy="130"
            rx="124"
            ry="44"
            stroke="rgba(255,255,255,0.16)"
            strokeWidth="0.8"
            strokeDasharray="3 4"
          />
        </g>

        {/* Central monochrome sphere */}
        <circle cx="218" cy="130" r="66" fill="url(#raiha-orb)" />
        {/* Crisp top-right crescent highlight */}
        <circle
          cx="218"
          cy="130"
          r="66"
          stroke="rgba(255,255,255,0.28)"
          strokeWidth="1"
        />
        <path
          d="M 164 96 A 64 64 0 0 1 268 92"
          stroke="rgba(255,255,255,0.55)"
          strokeWidth="1.4"
          strokeLinecap="round"
        />
      </svg>

      {/* Four floating contextual actions matching reference positions */}
      <button
        type="button"
        onClick={() => onActionSelect("Analyze")}
        className="absolute top-3 right-6 sm:right-10 inline-flex items-center gap-2 rounded-lg border border-[#252A30] bg-[#101316]/90 px-3 py-1.5 text-xs font-medium text-[#F5F5F5] shadow-lg backdrop-blur-sm transition-colors hover:border-[#D8DDE2] hover:bg-[#15191D] cursor-pointer"
      >
        <Sparkles className="h-3.5 w-3.5 text-[#D8DDE2]" />
        <span>Analyze</span>
      </button>

      <button
        type="button"
        onClick={() => onActionSelect("Search")}
        className="absolute top-[44%] right-1 sm:right-2 inline-flex items-center gap-2 rounded-lg border border-[#252A30] bg-[#101316]/90 px-3 py-1.5 text-xs font-medium text-[#F5F5F5] shadow-lg backdrop-blur-sm transition-colors hover:border-[#D8DDE2] hover:bg-[#15191D] cursor-pointer"
      >
        <Search className="h-3.5 w-3.5 text-[#D8DDE2]" />
        <span>Search</span>
      </button>

      <button
        type="button"
        onClick={() => onActionSelect("Generate")}
        className="absolute top-[50%] left-1 sm:left-4 inline-flex items-center gap-2 rounded-lg border border-[#252A30] bg-[#101316]/90 px-3 py-1.5 text-xs font-medium text-[#F5F5F5] shadow-lg backdrop-blur-sm transition-colors hover:border-[#D8DDE2] hover:bg-[#15191D] cursor-pointer"
      >
        <Box className="h-3.5 w-3.5 text-[#D8DDE2]" />
        <span>Generate</span>
      </button>

      <button
        type="button"
        onClick={() => onActionSelect("Collaborate")}
        className="absolute bottom-4 right-5 sm:right-8 inline-flex items-center gap-2 rounded-lg border border-[#252A30] bg-[#101316]/90 px-3 py-1.5 text-xs font-medium text-[#F5F5F5] shadow-lg backdrop-blur-sm transition-colors hover:border-[#D8DDE2] hover:bg-[#15191D] cursor-pointer"
      >
        <Users className="h-3.5 w-3.5 text-[#D8DDE2]" />
        <span>Collaborate</span>
      </button>
    </div>
  );
}
