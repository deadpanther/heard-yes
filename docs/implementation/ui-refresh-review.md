# Caller and staff UI refresh

Claude Opus 5.5 reviewed candidate `6d5fbc4` against `40591c4` without editing the repository.
The reviewer found no blockers, five small findings, and three product choices to resolve.

[Full review](t3-thread://v2/915d6db7-1101-49e9-81d7-95a7cf696fd5/thread:delegated-task:command%3Amcp%3Ad8f6d680-ec39-4c89-b8f2-4d4388385f53%3Adelegate-task%3Afront-desk-ui-refresh-review-20261111).

## Layout and readability

| Before | After |
|---|---|
| Separate headers and visual styles | A shared branded header, palette, card shadows, and active navigation for staff pages. The caller keeps a visitor-focused header without staff tabs |
| Small chat text and compact starting buttons | Larger messages, a two-column action grid, clearer descriptions, and generic copy for non-clinical profiles |
| The latest-message button used a fixed composer offset | The button sits inside the conversation area, above the composer even when voice or error text changes its height |
| A plain callback sign-in and sparse list feedback | A credential card, follow-up guide, filtered-view summaries, and explicit loading, error, and empty states |
| Dense workbench text and filters only | Larger fields and cards, loaded-request search, visible request/contact references, and a notice when the open request is outside the results |
| Crowded narrow navigation and small controls | Compact navigation at 320px, mobile sign-in before the guide, larger touch targets, single focus rings, and retained reduced-motion support |
| No repeatable UI render samples | A script builds synthetic samples with real components and the built route's stylesheet order. Test fixtures stay outside the product UI |

## Review corrections

- Workbench form resets now target its main content. They no longer change the shared header's
  inactive link colors or the Sign out button's font.
- Search retains its wrapper focus ring and suppresses the input's duplicate outline.
- Callback summaries use a named ARIA group.
- The render script reads stylesheet links from each built page in document order. It does not
  sort hashed CSS chunks by their filenames. A reverse-hash test covers this rule.
- Caller pages omit staff navigation. Staff links explicitly clear the current page's credential
  before leaving; the header explains the separate sign-in. This clears UI state, not the server token.
- Search keeps an open request and its unsaved work. A notice names that request when it is absent
  from the current results. Row references explain matches on IDs.
- The mobile sign-in moves ahead of the guide visually. The guide has no focusable controls,
  so the input remains the first form control in keyboard order.

The root applied these changes without a second delegated review. Backend code, proxy behavior,
voice hooks, package manifests, and lockfiles remain unchanged.

## Verification coverage

The original verification row combined different render checks. Its actual coverage was:

| Original sample | Widths inspected | Final CSS coverage at that point |
|---|---|---|
| Caller | 1280, 390, 320px | Only 320px followed the final CSS edits |
| Callback sign-in | 390px | Earlier CSS |
| Workbench sign-in | 1280px | Earlier CSS |
| Synthetic review | 390, 1280px | Earlier CSS |

After the review fixes, all four samples were regenerated with the final build and checked at
320, 390, and 1280px. All 12 reported no page overflow. Representative images were inspected for
caller 390px, callbacks 320px, workbench sign-in 1280px, and review 390px. The review sample now
includes a signed-in header and focused search. Computed styles at all three widths report:

- Sign out: `12px`, weight `550`.
- Inactive staff navigation: `rgb(95, 109, 102)`.
- Search input outline: `none`; wrapper outline: `solid`.

The corrected frontend suite passes 76 tests, including six-profile render checks, disabled
starting actions, search scope, staff-navigation credential clearing, and stylesheet order.
Frontend lint and the TypeScript/Next production build pass. Container and final release checks
are recorded in `decisions.tsv` when complete.

The samples use synthetic data and an 800px reference for viewport-based heights. They include a
manually composed review list with real detail/action components. They do not exercise live API
state, browser navigation, mobile keyboard behavior, devices, or voice. The backend suite was not
rerun for this frontend-only change. No hosted CI result is claimed.
