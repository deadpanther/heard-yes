import Link from "next/link";
import { brand } from "@/lib/brand";
import { Icon } from "@/components/Icon";
export function WorkspaceHeader(props: { page: "front-desk"; businessName?: string }) {
  return <header className="site-header workspace-header">
    <Link href="/" className="brand" aria-label={props.businessName ? `${props.businessName} home` : brand.homeLabel} prefetch={false}
      aria-current="page">
      <span className="brand-mark"><Icon name={brand.clinical ? "plus" : "chat"} /></span>
      {props.businessName ? <span className="brand-custom-name">{props.businessName}</span>
        : <span>{brand.wordmark}<span className="brand-subtitle">{brand.wordmarkSubtitle}</span></span>}
    </Link>
    <div className="workspace-header-meta">
      <span className="header-label">{brand.headerLabel}</span>
    </div>
  </header>;
}
