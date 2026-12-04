#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TickTick E-posta ile Görev ve Ek (Attachment) Gönderici Modülü
"""

import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.application import MIMEApplication
import requests
from config import CONFIG


def _smtp_ayarlari():
    host = (CONFIG.get("SMTP_HOST") or "smtp.gmail.com").strip()
    try:
        port = int(CONFIG.get("SMTP_PORT") or 465)
    except (TypeError, ValueError):
        port = 465
    user = (CONFIG.get("SMTP_USER") or CONFIG.get("GMAIL_USER") or "").strip()
    password = (CONFIG.get("SMTP_PASS") or CONFIG.get("GMAIL_APP_PASS") or "").replace(" ", "").strip()
    tt_email = (CONFIG.get("TICKTICK_EMAIL") or "").strip()
    return host, port, user, password, tt_email


def _smtp_baglan(host, port, user, password, timeout=15):
    if port == 465:
        server = smtplib.SMTP_SSL(host, port, timeout=timeout)
    else:
        server = smtplib.SMTP(host, port, timeout=timeout)
        server.ehlo()
        server.starttls()
        server.ehlo()
    server.login(user, password)
    return server


def smtp_dogrula():
    """SMTP kimlik bilgilerini e-posta göndermeden doğrular. Döner: (ok, mesaj)."""
    host, port, user, password, tt_email = _smtp_ayarlari()
    if not (user and password and tt_email):
        return False, "SMTP_USER/GMAIL_USER, SMTP_PASS/GMAIL_APP_PASS veya TICKTICK_EMAIL eksik"
    try:
        with _smtp_baglan(host, port, user, password, timeout=10):
            return True, f"{host}:{port} ({user})"
    except Exception as e:
        return False, f"{host}:{port} giriş hatası ({e}); GMAIL_APP_PASS veya SMTP_PASS yenilenmeli"


def _smtp_hatasi_bildir(mesaj):
    try:
        import defter
        if not defter.uyari_yeni_mi("smtp_auth_error", mesaj):
            return
    except Exception:
        pass
    token = CONFIG.get("TELEGRAM_BOT_TOKEN")
    chat_id = CONFIG.get("TELEGRAM_CHAT_ID")
    if token and chat_id:
        try:
            requests.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": chat_id, "text": mesaj},
                timeout=8,
            )
        except Exception:
            pass


def send_task_via_email(subject, body, attachment_paths=None):
    """
    TickTick'e e-posta yoluyla görev ve orijinal dosya ekleri (PDF, UDF vb.) gönderir.
    """
    host, port, user, password, tt_email = _smtp_ayarlari()
    if not (user and password and tt_email):
        print("⚠️ E-posta ile görev gönderilemedi: .env içinde GMAIL_USER/SMTP_USER, GMAIL_APP_PASS/SMTP_PASS ve TICKTICK_EMAIL olmalı.")
        return False
    msg = MIMEMultipart()
    msg["From"] = user
    msg["To"] = tt_email
    msg["Subject"] = subject

    # Gövde metni
    msg.attach(MIMEText(body, "plain", "utf-8"))

    # Dosya ekleri
    attached_count = 0
    if attachment_paths:
        for fpath in attachment_paths:
            if not fpath or not os.path.exists(fpath):
                continue
            fname = os.path.basename(fpath)
            try:
                with open(fpath, "rb") as f:
                    part = MIMEApplication(f.read(), Name=fname)
                # Türkçe karakterli dosya adları RFC 2231 ile kodlanır (aksi halde ek adı bozuluyordu)
                part.add_header("Content-Disposition", "attachment", filename=("utf-8", "", fname))
                msg.attach(part)
                attached_count += 1
            except Exception as e:
                print(f"⚠️ Dosya eklenemedi ({fname}): {e}")

    try:
        with _smtp_baglan(host, port, user, password, timeout=20) as server:
            server.sendmail(user, tt_email, msg.as_string())
        print(f"   ✉️ TickTick'e E-posta Gönderildi: {subject} ({attached_count} dosya eklendi)")
        return True
    except Exception as e:
        err_msg = (
            f"⚠️ SMTP E-posta gönderim hatası ({host}:{port}): {e}\n"
            f"   💡 GMAIL_APP_PASS / SMTP_PASS geçersiz veya süresi dolmuş olabilir; ekler şimdilik TickTick'e yüklenemedi."
        )
        print(err_msg)
        _smtp_hatasi_bildir(
            f"⚠️ Avukat Asistanı SMTP/E-posta Hatası: EYP ekleri TickTick'e gönderilemedi ({e}). "
            f"Lütfen .env içindeki GMAIL_APP_PASS veya SMTP_* ayarlarını yenileyin."
        )
        return False
