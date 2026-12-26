# Ad-Doha Foundation: plan for the working portal

`index.html` is a clickable sample. It has no database or payments, and changes are lost on reload. Its sign-in only shows how the screens behave: everything runs in the browser, so it protects nothing. Do not put real donor or child data in it.

## Portals and roles

| Role | Can do |
|---|---|
| Public visitor | Public site only: each child's ID, boy or girl, age range, primary or secondary, monthly need and totals; money received and paid out by month and purpose; donate as a guest. No names, institutions, news, results or single payments, and the server does not send them |
| Donor | Public site and own portal only: own donations and receipts; for children with a verified gift from them, the name, age, class, institution name (not the district), news, results and payments; notification preferences; change own password |
| Admin | All three: admin portal, public site, and any donor's portal (read only). Add and edit yatims, add donors and issue sign-in codes, verify donations, record payments, approve updates |
| Accountant (suggested) | Verify donations and record payments, but not edit child records |
| Institution (suggested) | Submit results, attendance and updates for its own students, for admin approval |

## Sign-in

- Donors can sign up themselves (name, mobile number or email, password) and are signed in at once. Sign-up only ever creates a donor, never an admin.
- Sign-up is refused for a mobile number or email that already has an account, so nobody can take over an existing donor's history.
- An admin can also add a donor and gets a one-time sign-in code, shown once, to pass on privately.
- A donor added that way signs in with the code and must set a password before seeing anything. The code then stops working.
- For the working portal: verify the mobile number or email (one-time code) before a new account is usable, limit repeated sign-ups, and word the "already has an account" message so it does not reveal who is registered.
- Passwords: at least 8 characters with a letter and a number. Donors can change their own.
- Forgotten password: an admin issues a new code, which also cancels the old password.
- Only hashes of passwords and codes are stored. Unused sign-in codes expire after 7 days.
- Admins need a second step: a 6-digit code from an authenticator app, set up at the first sign-in. If the phone is lost, `./manage reset_admin_code <login>` on the server starts the setup again. Admins are signed out after an hour without activity.
- Wrong attempts are limited per address (30 in 15 minutes), per address and account (6 in 15 minutes) and per account from all addresses (60 in an hour). Admin sign-ins and failures are in the audit log.
- Browsers are told to run only the site's own scripts and to refuse unencrypted connections.

## Languages

- The sample has an English / Bengali button in the header and remembers the choice.
- Names, sign-in IDs, codes, receipt and ID numbers, private family record values and anything a user types stay as written.
- The sample translates the page after drawing it. The working portal should use Django's own translation support, and store Bengali versions of content such as profiles and updates.
- Have a native speaker review the Bengali wording, especially religious and financial terms, before publishing.

## Records

- **Institution:** name, district, contact, verification documents
- **Yatim:** ID, boy or girl, date of birth (admin only), eligibility and its last review date, public name, private full details, institution, class, guardian consent, status
- **Family (admin only):** father's name, profession and cause of death; mother's name and profession; siblings count; address; current location; home district
- **Monthly need:** yatim, amount per month. The working portal should split it by head (education, food, clothes, medical)
- **Donation:** donor, yatim or general fund, amount, fund type, method, gateway reference, status. A gift to the general fund stays marked as one after a child is chosen for it
- **Document (admin only):** yatim, type (certificates, guardian's ID, proof of guardianship, consent, school paper, other), scanned file, date added
- **Allocation:** which donation funds which yatim and session
- **Payment:** yatim, head, amount, date, receipt scan, recorded by
- **Update:** yatim, text, results, submitted by, approved by
- **Audit log:** who changed what, and when

## Rules

- Donors pay by bKash, Nagad, Bangla QR or bank transfer only. The form asks for no frequency. It shows where to send the gift (number, QR or bank account), and the donor enters the amount sent and the transaction ID; each ID can be used once per method. An admin checks them against the bKash, Nagad or bank statement and enters the amount received at verification.

- A yatim is verified before receiving funds: the father has died. Support continues for boys until they turn 12 and for girls until they turn 18 or marry. The working portal should review eligibility regularly and stop new donations when it ends. Papers: father's death certificate, child's birth certificate, guardian's ID and proof of guardianship.
- Payments go to the child's verified legal guardian. A receipt is collected from the institution and matched to the payment before it counts as validated.

- A child's budget is the monthly need times the months ahead until support ends (12 for boys, 18 for girls). Months are whole calendar months, at least 1 while support lasts, and update by themselves from the date of birth.
- Still needed is the budget less the money in hand. Money already paid out covered past months and does not count. When support ends the child stays on record and no new gifts are accepted.
- Only verified donations count towards funding.
- A payment cannot exceed the balance held for that child.
- Zakat is held and reported separately.
- Financial records are never deleted. An admin cancels a wrong gift or payment with a reason; it stays on record, is shown as cancelled and is not counted. A gift that has been paid out can only be cancelled after its payment.
- Every access check happens on the server.

## Suggested technology

Django with PostgreSQL. Django's built-in admin can serve as the first admin portal, with custom screens for the donor portal and public site.

## Build order

1. Logins, roles, institutions and yatim profiles
2. Manual donations (bank transfer or mobile wallet reference), verification, payments, ledger
3. Donor portal with receipts and notifications
4. Online payment gateway
5. Institution logins
6. Bengali and English throughout (build the pages translatable from step 1)

## To decide before building

- Foundation registration and which payment gateway it can open an account with
- Hosting provider and domain, outside the office network
- Children's photos: decided that only admins and donors with a verified gift to that child see them, with the guardian's consent. Still to decide: how consent is recorded and when a photo is deleted
- How surplus money for a child is handled (carry forward or move to the general fund)
