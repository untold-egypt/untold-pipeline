# Untold Egypt: what you do yourself

Ten steps. About fifteen minutes in total, and you can do every one of them
with TalkBack and your voice. Nothing here costs money.

Two things I could not check before writing this, so I am saying them rather
than guessing: whether Telegram is already on your phone, and whether the bot
name you want is still free. If either goes differently, the step tells you
what to do.

## 1. Install Telegram (about 2 minutes)

Open the Play Store. Tap the search box at the top and say "Telegram".
The app you want is by Telegram FZ-LLC, the first result, and it is free.
Tap Install, then Open.

If Telegram is already on your phone, skip to step 2.

## 2. Sign in to Telegram (about 3 minutes)

Tap "Start Messaging". It asks for your phone number: type 1069367917 and
choose Egypt +20 from the country list, or type the full +201069367917.
Tap Next.

Telegram sends you a code. It usually arrives inside Telegram itself, and it
also comes by SMS. TalkBack reads it out. Type the five digits.

If it asks for your name, type anything you like. It is only a display name.

## 3. Find BotFather (about 1 minute)

At the top of the Telegram screen there is a search box. Tap it, type
BotFather, and open the result called "BotFather" with the blue check mark.
It is Telegram's own official bot.

Tap Start at the bottom.

## 4. Ask it for a new bot (about 2 minutes)

In the message box, type /newbot and send it.

It asks for a name for your bot. Type: Untold Egypt
Send.

It then asks for a username. This one has to end with the word bot. Try:
UntoldEgyptBot
Send. If it says that name is taken, add a number, for example
UntoldEgyptBot2, and send again.

## 5. Copy the token (about 2 minutes)

BotFather replies with a line that says "Use this token to access the HTTP
API" and then a long string of letters and numbers with a colon in the middle.
That string is the key to your bot.

Long-press on that message and choose Copy. Do not read it out and do not
type it by hand: it is long, and a single wrong character stops the whole
thing working.

## 6. Put the token in the vault (about 1 minute)

Open this link:

https://app.instinct.com/session/vault/fill?r=request_2Z3YLZ3F2A6QYJU4DWWL5KFOMRKEEZFG&src=whatsapp

It is a page with one field. Long-press the field, tap Paste, then tap Save.
The token goes into your vault, not into a chat, so it never sits in a
message where anyone could read it.

There is one switch on that page, about letting me copy this token into my
own workspace so I can set it up for you. Leave it on. If it is off I cannot
read the token, and you would have to type it into GitHub yourself.

The link works once and stays good for seven days.

## 7. Say hello to your own bot (about 1 minute)

Go back to the Telegram chat list. Your new bot is at the top. Open it, tap
Start, and send the word: hi

That one message is how the system learns which chat belongs to you. Nothing
works until you send it.

## 8. Tell me it is done

Say "the bot is ready" and I will take it from there.

---

## What happens after that

You message the bot one word, for example "Cleopatra" or "the lighthouse".
The pipeline writes the script, checks the facts against real sources, makes
the pictures and the narration, and publishes the Short to Untold Egypt.
Then the bot messages you back with the link.

Free limits mean one finished video a day, not more. If you send a second
topic the same day, it will wait for tomorrow rather than fail.

## If something goes wrong

If BotFather does not answer, the message box is at the bottom of the screen
and TalkBack says "Message". Double-tap it first, then speak.

If the token does not work, go back to BotFather, send /mybots, choose your
bot, and choose "API Token". It will show the token again so you can copy it
a second time.
