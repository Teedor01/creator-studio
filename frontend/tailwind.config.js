/** Studio palette: cool graphite surfaces, warm bone text, tungsten (studio light) accent. */
/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        ink: '#0e1116',
        panel: '#151a21',
        raised: '#1d232d',
        line: '#2a323e',
        bone: '#ebe7df',
        mute: '#8c95a5',
        accent: { DEFAULT: '#e9a93a', hover: '#f3bb55', fg: '#1a1204' },
        ok: '#5fc48a',
        bad: '#ef6b6b',
        info: '#6aa9ff',
      },
      fontFamily: {
        sans: ['"Segoe UI Variable"', 'Inter', 'system-ui', '-apple-system', 'Segoe UI', 'Roboto', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'ui-monospace', 'SFMono-Regular', 'Menlo', 'Consolas', 'monospace'],
      },
      keyframes: {
        sweep: { '0%': { transform: 'translateX(-100%)' }, '100%': { transform: 'translateX(350%)' } },
      },
      animation: { sweep: 'sweep 1.6s ease-in-out infinite' },
    },
  },
  plugins: [],
}
