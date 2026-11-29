import { useEffect, useState } from "react";
import { Package } from "lucide-react";
import { fetchAuthenticatedBlob } from "../lib/api";

interface AuthenticatedImageProps {
  apiPath: string;
  alt: string;
  className?: string;
}

/**
 * Fetches a protected owner/admin product image endpoint through the shared security-aware
 * binary API helper so previews work on inactive/suspended listings AND HTTP 401 invalidates
 * expired/revoked sessions consistently without false logouts on 403/404/network errors.
 */
export function AuthenticatedImage({
  apiPath,
  alt,
  className = "h-full w-full object-cover",
}: AuthenticatedImageProps) {
  const [objectUrl, setObjectUrl] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    let createdUrl: string | null = null;
    const controller = new AbortController();

    fetchAuthenticatedBlob(apiPath, controller.signal)
      .then((blob) => {
        if (!active) return;
        createdUrl = URL.createObjectURL(blob);
        setObjectUrl(createdUrl);
      })
      .catch(() => {
        if (active) setObjectUrl(null);
      });

    return () => {
      active = false;
      controller.abort();
      if (createdUrl) {
        URL.revokeObjectURL(createdUrl);
      }
    };
  }, [apiPath]);

  if (!objectUrl) {
    return (
      <div className="flex h-full w-full items-center justify-center text-slate-400">
        <Package className="h-5 w-5" aria-hidden="true" />
      </div>
    );
  }

  return <img src={objectUrl} alt={alt} className={className} />;
}
