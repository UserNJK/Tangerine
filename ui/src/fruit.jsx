// The citrus names. A workspace's purpose tells which fruit it is.
export const FRUITS = {
  tangerine: { name: "Tangerine", color: "#f07f13" },
  lime: { name: "Lime", color: "#5fa82e" },
  grapefruit: { name: "Grapefruit", color: "#e8625a" },
  lemon: { name: "Lemon", color: "#e0b400" },
};
export const FRUIT_OF = { "roe-eval": "tangerine", research: "lime", general: "grapefruit", terminal: "lemon" };

export function Fruit({ id, size = 40 }) {
  const { color } = FRUITS[id];
  return <svg className="fruit" width={size} height={size} viewBox="-20 -20 40 40" aria-hidden="true">
    <circle r="19" fill={color}/><circle r="16" fill="#fff8ea"/>
    {[0, 45, 90, 135, 180, 225, 270, 315].map(a =>
      <path key={a} transform={"rotate(" + a + ")"} d="M0-2.5 4.6-12.6Q0-16.4-4.6-12.6Z" fill={color} stroke={color} strokeWidth="1" strokeLinejoin="round"/>)}
  </svg>;
}
