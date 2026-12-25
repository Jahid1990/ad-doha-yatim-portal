# Ad-Doha Foundation portal

A clickable sample of a portal that raises funds for individual yatim (orphan) children, for education, food, clothes and medical needs. "Ad-Doha Foundation" is a working name.

## What is here

| File | Contents |
|---|---|
| `index.html` | The whole sample page: public site, donor portal and admin portal, in English and Bengali |
| `images/` | The foundation's logo (full logo, small icon and iPhone home screen icon) and two stock photos used on the overview page: [hero](https://unsplash.com/photos/person-reading-book-P0zoBLaXGSI) by Annie Spratt and [About us](https://unsplash.com/photos/library-tables-and-chairs-7o7DqXJArf4) by Tuyen Vo, under the Unsplash License. The photos do not show children the foundation supports |
| `images/qr-*.svg` | Placeholders for bKash, Nagad and Bangla QR, not real codes. Replace them with the foundation's own, and the other payment details in `PAY` in `index.html`. On the server, `ADDOHA_BKASH_NUMBER` sets the bKash number shown |
| `backend/` | Django demo backend for the same page: a database, sign-in and permission checks on the server, loaded with the made-up data |
| `deploy/` | Templates for running the demo behind nginx with PostgreSQL |
| `PLAN.md` | Plan for the working portal: roles, records, rules and build order |

Try it online: <https://jahid1990.github.io/ad-doha-yatim-portal/>

Or download `index.html` with the `images` folder and open it in a browser.

## The online page is a sample, not a working system

- All people, institutions and amounts are fictitious.
- The online sample has no server or database. Reloading the page resets everything.
- Neither the sample nor the demo backend takes payments.
- In the online sample, sign-in runs entirely in the browser and protects nothing. The sample accounts in the page are for demonstration only.
- The demo backend still serves `index.html` with the made-up sample data written in it. Remove that data before any real use.
- Do not put real donor or child data in it.
