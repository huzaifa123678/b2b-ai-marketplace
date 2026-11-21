import { useEffect, useState } from "react";
import { Package } from "lucide-react";
import { API_BASE_URL, getStoredToken } from "../lib/api";

interface AuthenticatedImageProps {
  apiPath: string;
  alt: string;
  className?: string;
}

/**
 * Fetches a protected owner/admin product image endpoint using the JWT Bearer header
 * so previews work even when the listing is inactive, out-of-stock, or admin-suspended.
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
    const token = getStoredToken();
    const headers: Record<string, string> = {};
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }

    fetch(`${API_BASE_URL}${apiPath}`, { headers })
      .then((res) => {
        if (!res.ok) throw new Error("Image unavailable");
        return res.blob();
      })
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
