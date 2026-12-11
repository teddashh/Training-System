import { brand } from "./brand";

/** The active pack supplies artwork, intrinsic size and accessible name. */
export default function Brand({ className = "", horizontal = false }: { className?: string; horizontal?: boolean }) {
  return <img className={"brand-logo " + (brand.uploadedLogo ? "uploaded-logo " : "") + className}
    src={horizontal ? brand.horizontalLogo : brand.logo}
    width={horizontal ? undefined : brand.logo_size[0]}
    height={horizontal ? undefined : brand.logo_size[1]} alt={brand.logo_alt} />;
}
