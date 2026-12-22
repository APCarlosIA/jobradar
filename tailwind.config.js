/** @type {import('tailwindcss').Config} */
const token = (name) => `var(--${name})`;
const pesos = Object.fromEntries(Array.from({ length: 101 }, (_, n) => [n, String(n)]));

// Los valores viven en static/input.css. Aquí se sustituye la paleta de Tailwind
// en lugar de ampliarla: un color fuera del sistema no genera CSS.
module.exports = {
  content: [
    './src/jobradar/web/templates/**/*.html',
    './src/jobradar/web/static/app.js',
  ],
  // El ancho de cada criterio es su peso (0-100), que solo se conoce al servir la página.
  safelist: [{ pattern: /^grow-\d+$/ }],
  theme: {
    colors: {
      transparent: 'transparent',
      current: 'currentColor',
      board: token('board'),
      deep: token('deep'),
      track: token('track'),
      ink: token('ink'),
      soft: token('soft'),
      line: token('line'),
      edge: token('edge'),
      chalk: token('chalk'),
      alert: token('alert'),
    },
    fontFamily: {
      sans: ['"Encode Sans"', 'sans-serif'],
      mono: ['ui-monospace', 'Menlo', 'Consolas', 'monospace'],
    },
    fontSize: {
      sm: ['0.875rem', '1.4'],
      base: ['1rem', '1.5'],
      lg: ['1.125rem', '1.3'],
      xl: ['1.75rem', '1.15'],
      '2xl': ['2.125rem', '1.1'],
      nota: ['2.75rem', '0.95'],
    },
    borderRadius: { none: '0', DEFAULT: token('radius') },
    boxShadow: {},
    flexGrow: { DEFAULT: '1', ...pesos },
    extend: {},
  },
  plugins: [],
};
