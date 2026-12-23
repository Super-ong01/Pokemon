import { useEffect, useState } from 'react';

export interface CardImageProps {
  src?: string | null;
  alt: string;
  cardCode?: string;
  priority?: 'high' | 'low' | 'normal';
  width?: number;
  height?: number;
  className?: string;
}

export function CardImage({
  src,
  alt,
  cardCode,
  priority = 'normal',
  width = 252,
  height = 352,
  className = '',
}: CardImageProps) {
  const [hasError, setHasError] = useState(false);

  useEffect(() => {
    setHasError(false);
  }, [src]);

  const showImage = Boolean(src && !hasError);

  const priorityProps =
    priority === 'high'
      ? { fetchPriority: 'high' as const }
      : priority === 'low'
        ? { fetchPriority: 'low' as const, loading: 'lazy' as const }
        : { loading: 'lazy' as const };

  return (
    <div className={`card-image-frame ${className}`.trim()}>
      {showImage && src ? (
        <img
          src={src}
          alt={alt}
          width={width}
          height={height}
          decoding="async"
          className="card-image-el"
          onError={() => setHasError(true)}
          {...priorityProps}
        />
      ) : (
        <div className="card-image-fallback" role="img" aria-label={alt}>
          <svg
            width="44"
            height="62"
            viewBox="0 0 63 88"
            fill="none"
            xmlns="http://www.w3.org/2000/svg"
            aria-hidden="true"
          >
            <rect
              x="2"
              y="2"
              width="59"
              height="84"
              rx="6"
              stroke="currentColor"
              strokeWidth="2.5"
              strokeOpacity="0.6"
            />
            <circle
              cx="31.5"
              cy="44"
              r="14"
              stroke="currentColor"
              strokeWidth="2.5"
              strokeOpacity="0.65"
            />
            <line
              x1="17.5"
              y1="44"
              x2="45.5"
              y2="44"
              stroke="currentColor"
              strokeWidth="2.5"
              strokeOpacity="0.65"
            />
            <circle
              cx="31.5"
              cy="44"
              r="4.5"
              fill="currentColor"
              fillOpacity="0.65"
            />
          </svg>
          {cardCode ? <span className="card-image-fallback-code">{cardCode}</span> : null}
        </div>
      )}
    </div>
  );
}
