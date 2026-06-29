export function Spotlight({ className = '', fill = 'white', ...props }) {
  return (
    <div
      className={`spotlight ${className}`}
      style={{
        position: 'absolute',
        pointerEvents: 'none',
        width: '400px',
        height: '400px',
        borderRadius: '50%',
        background: `radial-gradient(circle, ${fill}33 0%, transparent 70%)`,
        filter: 'blur(60px)',
        opacity: 0.4,
      }}
      {...props}
    />
  )
}
