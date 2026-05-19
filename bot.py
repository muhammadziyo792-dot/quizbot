import os
import logging
import asyncio
import re
import json
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, filters, ContextTypes
from docx import Document
from openai import OpenAI

# === SOZLAMALAR ===
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
client = OpenAI(api_key=OPENAI_API_KEY)
logging.basicConfig(level=logging.INFO)


# === FORMAT 1: ==== / ++++ (# = togri javob) ===
def parse_format1(paragraphs):
    questions = []
    current_q = None
    current_options = []
    correct_idx = None

    for text in paragraphs:
        if not text or text.startswith("==="):
            continue
        if text.startswith("++++"):
            if current_q and len(current_options) >= 2:
                questions.append({
                    "question": current_q,
                    "options": current_options,
                    "answer": correct_idx if correct_idx is not None else 0
                })
            current_q = None
            current_options = []
            correct_idx = None
            continue
        if text.startswith("# "):
            current_options.append(text[2:].strip())
            correct_idx = len(current_options) - 1
        elif current_q is not None:
            current_options.append(text)
        else:
            if "MAVZU" not in text and "===" not in text and len(text) > 5:
                current_q = text

    if current_q and len(current_options) >= 2:
        questions.append({
            "question": current_q,
            "options": current_options,
            "answer": correct_idx if correct_idx is not None else 0
        })
    return questions


# === FORMAT 2: 1. Savol / A) variant ===
def parse_format2(paragraphs):
    questions = []
    current_q = None
    current_options = []
    correct_idx = None

    for text in paragraphs:
        if not text:
            continue
        q_match = re.match(r'^(\d+)[.)]\s+(.+)', text)
        opt_match = re.match(r'^([A-Da-d])[.)]\s*(.+)', text)
        is_correct = bool(re.search(r'[*+]|\(togri\)|\(correct\)', text, re.IGNORECASE))

        if q_match:
            if current_q and len(current_options) >= 2:
                questions.append({
                    "question": current_q,
                    "options": current_options,
                    "answer": correct_idx if correct_idx is not None else 0
                })
            current_q = q_match.group(2).strip()
            current_options = []
            correct_idx = None
        elif opt_match and current_q:
            clean = re.sub(r'[*+]|\(togri\)|\(correct\)', '', opt_match.group(2), flags=re.IGNORECASE).strip()
            current_options.append(clean)
            if is_correct:
                correct_idx = len(current_options) - 1

    if current_q and len(current_options) >= 2:
        questions.append({
            "question": current_q,
            "options": current_options,
            "answer": correct_idx if correct_idx is not None else 0
        })
    return questions


# === FORMAT 3: Faqat savollar (variantsiz) ===
def parse_format3(paragraphs):
    questions = []
    for text in paragraphs:
        if not text or len(text) < 10:
            continue
        q_match = re.match(r'^(\d+)[.)]\s+(.+)', text)
        if q_match:
            questions.append({
                "question": q_match.group(2).strip(),
                "options": [],
                "answer": None
            })
        elif text.endswith("?") and len(text) > 15:
            questions.append({
                "question": text,
                "options": [],
                "answer": None
            })
    return questions


# === UNIVERSAL PARSER ===
def extract_questions(docx_path):
    doc = Document(docx_path)
    paragraphs = [p.text.strip() for p in doc.paragraphs]

    has_format1 = any(p.startswith("++++") or p.startswith("====") for p in paragraphs)
    if has_format1:
        result = parse_format1(paragraphs)
        if result:
            return result

    has_format2 = sum(1 for p in paragraphs if re.match(r'^[A-Da-d][.)]\s+', p)) >= 4
    if has_format2:
        result = parse_format2(paragraphs)
        if result:
            return result

    return parse_format3(paragraphs)


# === AI: TOGRI JAVOBNI ANIQLASH ===
def get_answer_from_ai(question, options):
    try:
        options_text = "\n".join([f"{i+1}. {o}" for i, o in enumerate(options)])
        prompt = f"Test savoliga togri javob raqamini yoz (1-{len(options)}). Faqat raqam.\n\nSavol: {question}\n{options_text}"
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": prompt}],
            max_tokens=5
        )
        text = response.choices[0].message.content.strip()
        match = re.search(r'\d', text)
        if match:
            return max(0, min(int(match.group()) - 1, len(options) - 1))
        return 0
    except Exception as e:
        logging.error(f"AI javob xatolik: {e}")
        return 0


# === AI: VARIANTLAR YARATISH ===
def generate_options_from_ai(question):
    try:
        prompt = f"""Savol uchun 4 ta javob varianti yarat.
Savol: {question}
Faqat JSON: {{"options": ["v1","v2","v3","v4"], "correct": 0}}
correct = togri javob indeksi (0-3). Boshqa hech narsa yozma."""

        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": prompt}],
            max_tokens=400
        )
        text = response.choices[0].message.content.strip()
        text = re.sub(r'```json|```', '', text).strip()
        data = json.loads(text)
        return data["options"], data["correct"]
    except Exception as e:
        logging.error(f"AI variant xatolik: {e}")
        return None, None


# === BOT HANDLERLARI ===
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Salom! Men Yakuniy Quiz Botman!\n\n"
        "Menga Word (.docx) fayl yuboring\n"
        "Men fayldagi testlarni o'qib, siz bilan quiz o'tkazaman!\n\n"
        "Qo'llab-quvvatlanadigan formatlar:\n"
        "- ==== / ++++ format (# = to'g'ri javob)\n"
        "- 1. Savol / A) variant format\n"
        "- Faqat savollar (AI variant yaratadi)\n\n"
        "Quizni to'xtatish: /stop"
    )


async def stop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    correct = context.user_data.get("correct", 0)
    wrong = context.user_data.get("wrong", 0)
    current = context.user_data.get("current", 0)
    questions = context.user_data.get("questions", [])
    total_done = correct + wrong

    if total_done > 0:
        percent = round((correct / total_done) * 100)
        if percent >= 90:
            baho = "A'lo!"
        elif percent >= 70:
            baho = "Yaxshi!"
        elif percent >= 50:
            baho = "Qoniqarli."
        else:
            baho = "Ko'proq o'qish kerak!"

        await update.message.reply_text(
            f"Quiz to'xtatildi!\n\n"
            f"NATIJA ({total_done}/{len(questions)} savol ishlandi)\n"
            f"To'g'ri:   {correct} ta\n"
            f"Noto'g'ri: {wrong} ta\n"
            f"Foiz:      {percent}%\n\n"
            f"{baho}\n\nYangi quiz uchun fayl yuboring!"
        )
    else:
        await update.message.reply_text(
            "Quiz to'xtatildi!\nHali hech qanday savol ishlanmadi.\n\nYangi quiz uchun fayl yuboring!"
        )
    context.user_data.clear()


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    doc = update.message.document
    if not doc.file_name.endswith('.docx'):
        await update.message.reply_text("Faqat .docx fayl yuboring!")
        return

    msg = await update.message.reply_text("Fayl o'qilmoqda...")

    file = await context.bot.get_file(doc.file_id)
    file_path = f"temp_{update.effective_user.id}.docx"
    await file.download_to_drive(file_path)

    questions = extract_questions(file_path)

    if not questions:
        await msg.edit_text(
            "Faylda savollar topilmadi.\n\n"
            "Qo'llab-quvvatlanadigan formatlar:\n"
            "- ==== / ++++ (# = to'g'ri javob)\n"
            "- 1. Savol / A) variant\n"
            "- Raqamlangan savollar ro'yxati"
        )
        return

    ai_count = 0
    total = len(questions)

    for i, q in enumerate(questions):
        if not q["options"]:
            await msg.edit_text(f"AI variantlar yaratyapti... ({i+1}/{total})")
            options, correct = generate_options_from_ai(q["question"])
            if options:
                q["options"] = options
                q["answer"] = correct if correct is not None else 0
                ai_count += 1
        elif q["answer"] is None:
            await msg.edit_text(f"AI javob aniqlamoqda... ({i+1}/{total})")
            q["answer"] = get_answer_from_ai(q["question"], q["options"])
            ai_count += 1

    valid_q = [q for q in questions if len(q.get("options", [])) >= 2]

    if not valid_q:
        await msg.edit_text("Savollar topildi lekin variantlar yaratilmadi. Qayta urining.")
        return

    context.user_data["all_questions"] = valid_q

    counts = [25, 35, 45, 50]
    buttons = []
    row = []
    for c in counts:
        if c <= len(valid_q):
            row.append(InlineKeyboardButton(f"{c} ta", callback_data=f"count_{c}"))
            if len(row) == 2:
                buttons.append(row)
                row = []
    if row:
        buttons.append(row)
    buttons.append([InlineKeyboardButton(f"Hammasi ({len(valid_q)} ta)", callback_data=f"count_{len(valid_q)}")])

    await msg.edit_text(
        f"{len(valid_q)} ta savol topildi!\n"
        f"AI {ai_count} ta savolni to'ldirdi\n\n"
        "Nechta savol ishlashni xohlaysiz?",
        reply_markup=InlineKeyboardMarkup(buttons)
    )


async def handle_count(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    count = int(query.data.split("_")[1])
    all_q = context.user_data.get("all_questions", [])
    context.user_data["questions"] = all_q[:count]

    await query.edit_message_text(
        f"{count} ta savol tanlandi!\n\nHar bir savolga necha sekund vaqt?",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("15 sek", callback_data="time_15"),
             InlineKeyboardButton("20 sek", callback_data="time_20")],
            [InlineKeyboardButton("30 sek", callback_data="time_30"),
             InlineKeyboardButton("45 sek", callback_data="time_45")],
            [InlineKeyboardButton("60 sek", callback_data="time_60")]
        ])
    )


async def handle_time(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    time_limit = int(query.data.split("_")[1])
    context.user_data["time_limit"] = time_limit
    context.user_data["current"] = 0
    context.user_data["correct"] = 0
    context.user_data["wrong"] = 0
    context.user_data["answered"] = False
    await query.edit_message_text(f"Quiz boshlanmoqda! Har bir savolga {time_limit} sekund!")
    await asyncio.sleep(1)
    await send_question(update, context)


async def send_question(update: Update, context: ContextTypes.DEFAULT_TYPE):
    questions = context.user_data.get("questions", [])
    current = context.user_data.get("current", 0)
    time_limit = context.user_data.get("time_limit", 30)

    if current >= len(questions):
        await show_result(update, context)
        return

    q = questions[current]
    labels = ["A", "B", "C", "D"]
    buttons = []
    for i, opt in enumerate(q["options"][:4]):
        short = opt[:40] + "..." if len(opt) > 40 else opt
        buttons.append([InlineKeyboardButton(f"{labels[i]}) {short}", callback_data=f"ans_{i}")])

    chat_id = update.effective_chat.id
    msg = await context.bot.send_message(
        chat_id=chat_id,
        text=f"Savol {current+1}/{len(questions)}\nVaqt: {time_limit} sekund\n\n{q['question']}",
        reply_markup=InlineKeyboardMarkup(buttons)
    )

    context.user_data["current_msg_id"] = msg.message_id
    context.user_data["answered"] = False

    async def timeout():
        await asyncio.sleep(time_limit)
        if not context.user_data.get("answered", True):
            context.user_data["answered"] = True
            context.user_data["wrong"] = context.user_data.get("wrong", 0) + 1
            correct_idx = q["answer"]
            correct_text = q["options"][correct_idx] if correct_idx < len(q["options"]) else "?"
            try:
                await context.bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=msg.message_id,
                    text=f"Vaqt tugadi!\n\n{q['question']}\n\nTo'g'ri javob: {correct_text}"
                )
            except Exception:
                pass
            context.user_data["current"] = context.user_data.get("current", 0) + 1
            await asyncio.sleep(1)
            await send_question(update, context)

    asyncio.create_task(timeout())


async def handle_answer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if context.user_data.get("answered", False):
        return

    context.user_data["answered"] = True
    questions = context.user_data.get("questions", [])
    current = context.user_data.get("current", 0)

    if current >= len(questions):
        return

    q = questions[current]
    user_ans = int(query.data.split("_")[1])
    correct_ans = q["answer"]
    correct_text = q["options"][correct_ans] if correct_ans < len(q["options"]) else "?"

    if user_ans == correct_ans:
        context.user_data["correct"] = context.user_data.get("correct", 0) + 1
        result = f"To'g'ri!\n\n{q['question']}\n\nJavob: {correct_text}"
    else:
        context.user_data["wrong"] = context.user_data.get("wrong", 0) + 1
        result = f"Noto'g'ri!\n\n{q['question']}\n\nTo'g'ri javob: {correct_text}"

    await query.edit_message_text(result)
    context.user_data["current"] = current + 1
    await asyncio.sleep(1)
    await send_question(update, context)


async def show_result(update: Update, context: ContextTypes.DEFAULT_TYPE):
    correct = context.user_data.get("correct", 0)
    wrong = context.user_data.get("wrong", 0)
    total = len(context.user_data.get("questions", []))
    percent = round((correct / total) * 100) if total > 0 else 0

    if percent >= 90:
        baho = "A'lo! Zo'r natija!"
    elif percent >= 70:
        baho = "Yaxshi! Davom eting!"
    elif percent >= 50:
        baho = "Qoniqarli. Yana o'qing!"
    else:
        baho = "Ko'proq o'qish kerak!"

    await context.bot.send_message(
        chat_id=update.effective_chat.id,
        text=(
            f"YAKUNIY NATIJA\n"
            f"To'g'ri:   {correct} ta\n"
            f"Noto'g'ri: {wrong} ta\n"
            f"Jami:      {total} ta\n"
            f"Foiz:      {percent}%\n\n"
            f"{baho}\n\n"
            f"Yangi quiz uchun fayl yuboring!"
        )
    )
    context.user_data.clear()


# === ASOSIY ===
def main():
    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("stop", stop))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(CallbackQueryHandler(handle_count, pattern="^count_"))
    app.add_handler(CallbackQueryHandler(handle_time, pattern="^time_"))
    app.add_handler(CallbackQueryHandler(handle_answer, pattern="^ans_"))
    print("Bot ishga tushdi!")
    app.run_polling()


if __name__ == "__main__":
    main()