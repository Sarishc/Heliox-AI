# Heliox Brand

Heliox uses a geometric H monogram formed by two interlocking ribbons. The
construction references a helix and the opposing cost/performance signals that
the product helps teams reconcile.

## Assets

- `assets/brand/concept-02-mark.svg` — standalone source mark
- `assets/brand/concept-02-wordmark.svg` — dark-background lockup
- `assets/brand/heliox-mark-{16,32,64,180,512}.png` — raster exports
- `assets/brand/favicon.ico` — 16/32/64px browser icon

SVG is the source of truth. Raster assets should be regenerated from it rather
than edited directly.

## Color

| Token | Hex | Use |
|---|---|---|
| Signal | `#8B5CF6` | The mark |
| Trace | `#C4B5FD` | Highlights and helix crossover |
| Lavender | `#CBB3FB` | Main actions and single-series data on the dark theme |
| Deep violet | `#6A3BD6` | The same on the light theme |
| Idle | `#F2CF63` | GPU time that was paid for and not used, and nothing else |
| Black | `#000000` | Dark canvas; panels are `#161618` |
| White | `#F8FAFC` | Wordmark and high-emphasis text |

The app has no blue. The tokens live in `apps/app/styles/design-tokens.css`. The colours that tell GPU types
apart are checked for colour-blind readers: keep their order.

## Usage

- Preserve clear space equal to the width of one vertical monogram stem.
- Use the standalone mark at 16–48px and the full lockup above 120px wide.
- On light backgrounds, use Black for the wordmark.
- Keep the monogram upright and preserve its original proportions.
- Do not stretch, rotate, outline, add a container tile, or substitute colors.
- Do not place the mark on visually noisy imagery or low-contrast backgrounds.
