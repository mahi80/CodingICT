"use client";

import { useState } from "react";
import PipelineStack from "./PipelineStack";
import TrustRing from "./TrustRing";

// One section, two 3D views: the path a note takes, and why teams trust the result.
export default function HowTrust() {
  const [tab, setTab] = useState<"path" | "trust">("path");
  return (
    <div className="howtrust">
      <div className="seg" role="tablist" aria-label="How it works">
        <button role="tab" type="button" aria-selected={tab === "path"} className={tab === "path" ? "on" : ""} onClick={() => setTab("path")}>The path</button>
        <button role="tab" type="button" aria-selected={tab === "trust"} className={tab === "trust" ? "on" : ""} onClick={() => setTab("trust")}>Why teams trust it</button>
      </div>
      {tab === "path" ? <PipelineStack /> : <div className="ring-panel"><TrustRing /></div>}
    </div>
  );
}
