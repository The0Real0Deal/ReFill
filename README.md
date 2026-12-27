# ReFill v2.0.0 — PDF & Image Workspace

תוכנת שולחן עבודה ל-Windows (בנויה ב-PyQt6) לעריכת טקסט, מספרים וניקוי מסמכי PDF מרובי עמודים ותמונות סרוקות בעברית (RTL) ובאנגלית (LTR).

---

## Code Signing Policy (SignPath Foundation)

Free code signing provided by [SignPath.io](https://signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

* **Signing Scope:** Official Windows binaries (`ReFill.exe` and `ReFill_Setup.exe`) are built strictly on GitHub-hosted `windows-latest` runners from the `main` branch and tagged releases via [`.github/workflows/release-and-sign.yml`](.github/workflows/release-and-sign.yml), then submitted to SignPath.io for signing.
* **Team Roles:**
  * **Committers & Reviewers:** [@The0Real0Deal](https://github.com/The0Real0Deal) (project maintainer).
  * **Approvers:** [@The0Real0Deal](https://github.com/The0Real0Deal) (manual approval required in SignPath before release certificates sign any artifact).
* **Privacy Statement:** Full documents (PDFs and images) are processed and saved strictly on the user's computer and are never uploaded in full to any server. Network requests are made only when explicitly triggered by the user or application lifecycle (optional encrypted selection crop for AI text/font matching, license verification via Polar.sh, update check via Cloudflare R2, and anonymized usage telemetry). See our full [Privacy Policy](https://refill-website-one.vercel.app/privacy).

---

## ארכיטקטורה ואבטחה

* **אפס מפתחות API בקליינט:** כל הקריאות ל-Gemini Vision, Supabase (`device_trials`) ו-PostHog עוברות דרך שרת ה-Proxy המאובטח ב-Vercel (`api/`). אין שום מפתח API סודי במאגר הקוד או בקבצי ה-EXE.
* **ניסיון חינם בצד השרת:** 12 עריכות AI חינם לכל מחשב (מזוהה ע"י SHA-256 Hardware ID), עם הגבלת אבטחה של עד 2 מכשירים לכל IP מוצפן ב-30 יום.
* **רישוי Polar.sh:** אימות וניהול מפתחות רישיון דרך Polar Customer Portal API, עם הצפנת Windows DPAPI מקומית (`%AppData%\ReFill\license.dat`) ותמיכה בחסד אופליין של עד 3 ימים לבעלי רישיון Pro פעיל.
* **עדכון אוטומטי מאובטח:** בדיקת `Ver.json` מ-Cloudflare R2 עם אימות `SHA-256` מלא והחלפה שקטה.

---

## הגדרת SignPath ב-GitHub (לאחר אישור הבקשה)

1. פתח ריפו ציבורי ב-GitHub ודחוף את הענף `main`.
2. הגש בקשה לרישיון קוד פתוח חינמי ב־`https://signpath.org/open-source`.
3. לאחר האישור, הגדר ב-GitHub Repository → **Settings → Secrets and variables → Actions**:
   * **Secret:** `SIGNPATH_API_TOKEN`
   * **Variables:**
     * `SIGNPATH_ORGANIZATION_ID` (מזהה הארגון שלך מ-SignPath)
     * `SIGNPATH_PROJECT_SLUG` (ברירת מחדל: `refill`)
     * `SIGNPATH_SIGNING_POLICY_SLUG` (ברירת מחדל: `release-signing`)
4. צור GitHub Release חדש עם תג גרסה (למשל `v2.0.0`) — ה-Workflow יבנה את `ReFill.exe` ו-`ReFill_Setup.exe`, ישלח לחתימה ב-SignPath, ויעלה את הקבצים החתומים + `Ver.json` אוטומטית ל-Release.

---

## בדיקות אוטומטיות

```powershell
# בדיקות שרת ה-API (Node.js)
node tests/test_api.js

# בדיקות קליינט, אבטחה, דיאלוגים ודחיסת תמונות (Python)
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

---

## בנייה מקומית (ללא UPX למניעת התראות שווא)

```bat
build_exe.bat
```
או לבנייה מלאה כולל מתקין גרפי + עדכון אוטומטי של `SHA-256` ב-`Ver.json`:
```bat
build_installer.bat
```

## License

MIT License — see [LICENSE](LICENSE).
