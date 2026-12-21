# Privacy Policy for Mailer

_Effective 21 December 2026_

Mailer is a personal, open-source desktop tool that sends emails from the user's own Gmail account. It runs entirely on the user's own computer. There is no Mailer server, website backend or cloud service.

## What Mailer accesses

Mailer asks Google for one permission:

| Permission | Why |
|---|---|
| `https://www.googleapis.com/auth/gmail.send` | To send the emails you choose to send, from your Gmail account |

Mailer **cannot** read, search, modify or delete your existing emails, contacts, calendar or any other Google data. It only sends messages that you queue.

## What data Mailer handles, and where it stays

All data stays on your computer, in the app's `data/` folder:

- **Google sign-in token** (`token.json`), used to send email on your behalf
- **Send history** (`mailer.db`): recipient addresses, names and companies you enter, the template used, the subject and the send status
- **Logs** (`mailer.log`)

Your templates, settings and attachments (such as a resume) also stay in local files you control.

Mailer does **not**:

- send your data to the developer or any third party
- use analytics, tracking pixels, advertising or telemetry
- sell, share or transfer Google user data
- use Google user data to train AI or machine-learning models

The only network traffic is between your computer and Google's APIs, to sign in and to send the emails you queue.

## Google API Services User Data Policy

Mailer's use and transfer of information received from Google APIs adheres to the [Google API Services User Data Policy](https://developers.google.com/terms/api-services-user-data-policy), including the Limited Use requirements.

## Removing access and data

- **Revoke access** at any time at <https://myaccount.google.com/permissions>: select **Mailer → Delete all connections**.
- **Delete local data** by deleting the `data/` folder in your Mailer directory.

## Changes

Updates to this policy will be published in this file, in the project's repository.

## Contact

For questions, open an issue at <https://github.com/Rithvik-Rajesh/Mailer/issues>.
