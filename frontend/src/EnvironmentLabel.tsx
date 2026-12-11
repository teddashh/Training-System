import { createContext, useContext } from "react";

export const EnvironmentLabelContext = createContext("");

export default function EnvironmentLabel({ className = "" }: { className?: string }) {
  const label = useContext(EnvironmentLabelContext);
  return label ? <span className={`badge environment-label ${className}`}>{label}</span> : null;
}
