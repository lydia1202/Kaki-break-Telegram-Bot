# Kaki Break

StandUp Buddy, also known as **Kaki Break**, is a Telegram bot designed to help students reduce prolonged sitting while studying.

The bot sends configurable movement reminders, suggests short physical activities, tracks completed breaks, supports challenges and groups, and provides progress statistics. It was developed as part of a health communication campaign about sedentary behaviour.

## Features

- Configurable study-break reminders
- Short movement and hydration activities
- Break check-ins and progress tracking
- Daily health tips
- Weekly goals and personal statistics
- Community challenges
- Group leaderboards
- User-submitted tips and feedback
- Persistent storage using Google Sheets

## Requirements

- Python 3.10 or newer
- A Telegram bot token from [BotFather](https://t.me/BotFather)
- A Google Cloud service account
- A Google Sheet shared with the service account

## Create a virtual environment:
python -m venv .venv

## Activate it on Windows:
.venv\Scripts\Activate.ps1

## Activate it on macOS or Linux:
source .venv/bin/activate

## Telegram Setup
1. Open BotFather in Telegram.
2. Send /newbot.
3. Follow the instructions to create your bot.
4. Copy the bot token provided by BotFather.
5. Store the token in your local .env file.
Never publish your Telegram bot token.

## Google Sheets Setup
1. Create a project in the Google Cloud Console.
2. Enable the Google Sheets API and Google Drive API.
3. Create a service account.
4. Generate and download a JSON key for the service account.
5. Save the key locally as creds.json.
6. Create a Google Sheet named StandUp Buddy Data, or use another name.
7. Open creds.json and locate the client_email value.
8. Share the Google Sheet with that email address and grant it Editor access.
Never commit creds.json to GitHub because it contains a private key.

## Installation

Start the bot with:
python bot.py

## Bot Commands
Command	Purpose:
/start -	Register, provide consent and begin using the bot\
/study -	Start a study session with movement reminders\
/stop	- Stop the current study session\
/interval -	Change the reminder interval\
/tip - Receive a health or movement tip\
/stats -	View personal activity statistics\
/challenge -	View or join the current challenge\
/nickname	- Set a display nickname\
/creategroup -	Create a group\
/joingroup	- Join an existing group\
/leavegroup	- Leave the current group\
/leaderboard	- View group progress\
/sharetip	- Submit a community tip\
/tips	- View approved community tips\
/feedback -	Submit feedback\
/help	- Display the available commands

## Privacy
The bot stores users' numerical Telegram IDs so that reminders and activity records can be associated with the correct user. It does not require users to provide their real names.

## Activity, challenge, group, tip and feedback data may be stored in Google Sheets. Anyone deploying this bot should:
- Restrict access to the associated Google Sheet.
- Keep the service-account credentials private.
- Inform users about what information is collected.
- Avoid collecting unnecessary personal information.
- Delete stored data when it is no longer needed.
- Follow applicable research, institutional and data-protection requirements.
This project should not be presented as providing medical advice. Movement suggestions should be adapted to each user's health, mobility and physical environment.

## Project Context
Kaki Break was developed for a health communication and behaviour-change project addressing sedentary behaviour among students. Its goal is to make regular movement breaks approachable, social and easy to incorporate into study sessions.

Clone the repository:

```bash
git clone https://github.com/YOUR-USERNAME/StandUpBuddy.git
cd StandUpBuddy

