from __future__ import annotations

import csv
import json
import random
import time
from dataclasses import dataclass, asdict
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

from owlready2 import get_ontology


# ----------------------------
# Student Model (ITS)
# ----------------------------
@dataclass
class StudentModel:
    # performance
    total_attempts: int = 0
    correct_attempts: int = 0
    correct_streak: int = 0
    best_streak: int = 0

    # tracking weakness by table (multiplier b)
    mistakes_by_table: dict[int, int] = None

    # adaptive control
    difficulty_override: str = ""  # "", "easy", "medium", "hard"
    auto_adapt: bool = True

    # hint usage
    hints_used: int = 0

    # last N attempts (for dashboard)
    recent: list[dict] = None

    def __post_init__(self):
        if self.mistakes_by_table is None:
            self.mistakes_by_table = {}
        if self.recent is None:
            self.recent = []

    @property
    def accuracy(self) -> float:
        if self.total_attempts == 0:
            return 0.0
        return (self.correct_attempts / self.total_attempts) * 100.0

    def add_attempt(self, a: int, b: int, user: int, correct: int, is_correct: bool, diagnosis: str, elapsed_s: float):
        self.total_attempts += 1
        if is_correct:
            self.correct_attempts += 1
            self.correct_streak += 1
            self.best_streak = max(self.best_streak, self.correct_streak)
        else:
            self.correct_streak = 0
            self.mistakes_by_table[b] = self.mistakes_by_table.get(b, 0) + 1

        self.recent.append({
            "time": time.strftime("%H:%M:%S"),
            "a": a, "b": b,
            "user": user,
            "correct": correct,
            "ok": is_correct,
            "diagnosis": diagnosis,
            "elapsed_s": round(elapsed_s, 2),
        })
        # keep last 25
        self.recent = self.recent[-25:]


class MultiplicationITS(tk.Tk):
    """
    Ontology chain EXACTLY (as per your diagram):
        Student -> Feedback -> Answer -> MultiplicationProblem -> Session

    Object properties expected:
        Student.hasFeedback -> Feedback
        Feedback.feedbackForAnswer -> Answer
        Answer.answerForProblem -> MultiplicationProblem
        MultiplicationProblem.problemInSession -> Session

    We keep this chain unchanged.

    ITS intelligence (diagnosis/adaptation/hints/analytics) is in the app layer,
    and we store student model in JSON + export CSV logs.
    """

    def __init__(self):
        super().__init__()
        self.title("Ontology-Based Multiplication ITS (Diagram-Matching)")
        self.geometry("980x640")
        self.minsize(860, 560)
        self.configure(bg="#0b1220")

        # Files
        self.rdf_path = (Path(__file__).parent / "ontology.rdf").resolve()
        self.student_json_path = (Path(__file__).parent / "student_model.json").resolve()
        self.session_csv_path = (Path(__file__).parent / "session_log.csv").resolve()

        # Ontology / individuals
        self.onto = None
        self.student = None
        self.feedback = None
        self.answer = None
        self.problem = None
        self.session = None

        # Current question state
        self.a = 0
        self.b = 0
        self.correct = 0
        self.question_started_at = time.time()
        self.hint_step = 0  # 0,1,2,3 progressive hints

        # From ontology (metadata)
        self._difficulty_from_ontology = "easy"
        self._correct_feedback_text = "Well done! The answer is correct."

        # ITS student model
        self.model = self._load_student_model()

        # UI vars
        self.status_var = tk.StringVar(value="Ready.")
        self.meta_var = tk.StringVar(value="Student: — | Session: — | Difficulty: —")
        self.score_var = tk.StringVar(value="Score: 0 / 0 | Accuracy: 0.0% | Streak: 0")
        self.question_var = tk.StringVar(value="— × — = ?")
        self.feedback_var = tk.StringVar(value="Feedback will appear here.")
        self.mode_var = tk.StringVar(value="Practice")  # Practice / Review Weak / Timed
        self.auto_adapt_var = tk.BooleanVar(value=self.model.auto_adapt)
        self.override_var = tk.StringVar(value=self.model.difficulty_override or "")

        self._setup_style()
        self._build_ui()

        self._load_chain_from_ontology()
        self._next_question()

    # ----------------------------
    # UI + Styling
    # ----------------------------
    def _setup_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass

        style.configure("TFrame", background="#0b1220")
        style.configure("TLabel", background="#0b1220", foreground="#e5e7eb", font=("Segoe UI", 11))
        style.configure("Title.TLabel", font=("Segoe UI", 18, "bold"), foreground="#f9fafb", background="#0b1220")
        style.configure("Sub.TLabel", font=("Segoe UI", 11), foreground="#94a3b8", background="#0b1220")

        style.configure("Card.TFrame", background="#0f1b33")
        style.configure("CardText.TLabel", background="#0f1b33", foreground="#e5e7eb", font=("Segoe UI", 11))
        style.configure("Hint.TLabel", background="#0f1b33", foreground="#93c5fd", font=("Segoe UI", 11))
        style.configure("Big.TLabel", background="#0f1b33", foreground="#f9fafb", font=("Segoe UI", 30, "bold"))

        style.configure("Accent.TButton", font=("Segoe UI", 11, "bold"), padding=(12, 8))
        style.configure("Soft.TButton", font=("Segoe UI", 11), padding=(12, 8))
        style.configure("TEntry", font=("Segoe UI", 18))

    def _build_ui(self):
        root = ttk.Frame(self, padding=18)
        root.pack(fill="both", expand=True)

        header = ttk.Frame(root)
        header.pack(fill="x")
        ttk.Label(header, text="Multiplication Intelligent Tutoring System (ITS)", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            header,
            text="Keeps ontology diagram chain: Student → Feedback → Answer → Problem → Session. Adds diagnosis, hints, adaptation, analytics.",
            style="Sub.TLabel",
        ).pack(anchor="w", pady=(4, 0))

        # top actions
        top = ttk.Frame(root)
        top.pack(fill="x", pady=(14, 10))

        ttk.Label(top, textvariable=self.status_var, style="Sub.TLabel").pack(side="left")

        ttk.Button(top, text="Reload Ontology", style="Soft.TButton", command=self._reload).pack(side="right", padx=(10, 0))
        ttk.Button(top, text="Export Session CSV", style="Soft.TButton", command=self._export_csv).pack(side="right", padx=(10, 0))

        # Notebook tabs
        nb = ttk.Notebook(root)
        nb.pack(fill="both", expand=True)

        tutor_tab = ttk.Frame(nb)
        analytics_tab = ttk.Frame(nb)
        nb.add(tutor_tab, text="Tutor")
        nb.add(analytics_tab, text="Analytics")

        # ---------------- Tutor tab ----------------
        card = ttk.Frame(tutor_tab, style="Card.TFrame", padding=18)
        card.pack(fill="both", expand=True, padx=2, pady=2)

        ttk.Label(card, textvariable=self.meta_var, style="CardText.TLabel").pack(anchor="w")
        ttk.Label(card, textvariable=self.score_var, style="CardText.TLabel").pack(anchor="w", pady=(6, 0))

        # controls row
        ctrl = ttk.Frame(card, style="Card.TFrame")
        ctrl.pack(fill="x", pady=(10, 6))

        ttk.Label(ctrl, text="Mode:", style="CardText.TLabel").grid(row=0, column=0, sticky="w")
        mode = ttk.Combobox(ctrl, textvariable=self.mode_var, values=["Practice", "Review Weak", "Timed (30s)"], width=14, state="readonly")
        mode.grid(row=0, column=1, sticky="w", padx=(8, 16))
        mode.bind("<<ComboboxSelected>>", lambda e: self._next_question())

        ttk.Checkbutton(ctrl, text="Auto-adapt difficulty", variable=self.auto_adapt_var, command=self._save_student_model).grid(
            row=0, column=2, sticky="w", padx=(0, 16)
        )

        ttk.Label(ctrl, text="Override:", style="CardText.TLabel").grid(row=0, column=3, sticky="w")
        ov = ttk.Combobox(ctrl, textvariable=self.override_var, values=["", "easy", "medium", "hard"], width=10, state="readonly")
        ov.grid(row=0, column=4, sticky="w", padx=(8, 0))
        ov.bind("<<ComboboxSelected>>", lambda e: self._save_student_model())

        ttk.Separator(card).pack(fill="x", pady=14)

        ttk.Label(card, textvariable=self.question_var, style="Big.TLabel").pack(anchor="w")

        ttk.Label(card, text="Enter answer and press Enter. Use Hint for progressive help.", style="Hint.TLabel").pack(
            anchor="w", pady=(10, 12)
        )

        form = ttk.Frame(card, style="Card.TFrame")
        form.pack(fill="x")

        ttk.Label(form, text="Your answer:", style="CardText.TLabel").grid(row=0, column=0, sticky="w")
        self.answer_entry = ttk.Entry(form, width=10)
        self.answer_entry.grid(row=0, column=1, sticky="w", padx=(10, 0))
        self.answer_entry.bind("<Return>", lambda e: self._check())

        ttk.Button(form, text="Check", style="Accent.TButton", command=self._check).grid(row=0, column=2, padx=(12, 0))
        ttk.Button(form, text="Hint", style="Soft.TButton", command=self._hint).grid(row=0, column=3, padx=(10, 0))
        ttk.Button(form, text="Next", style="Soft.TButton", command=self._next_question).grid(row=0, column=4, padx=(10, 0))
        ttk.Button(form, text="Reset Model", style="Soft.TButton", command=self._reset_model).grid(row=0, column=5, padx=(10, 0))

        ttk.Separator(card).pack(fill="x", pady=14)

        # multi-line explanation box
        self.feedback_text = tk.Text(card, height=10, wrap="word", font=("Segoe UI", 11), bg="#0f1b33", fg="#e5e7eb",
                                     insertbackground="#e5e7eb", relief="flat")
        self.feedback_text.pack(fill="both", expand=False)
        self._set_feedback("Feedback will appear here.")

        # ---------------- Analytics tab ----------------
        aroot = ttk.Frame(analytics_tab, padding=18)
        aroot.pack(fill="both", expand=True)

        self.analytics_label = ttk.Label(aroot, text="", style="TLabel", justify="left")
        self.analytics_label.pack(anchor="w", pady=(0, 10))

        cols = ("time", "question", "your", "correct", "ok", "diagnosis", "sec")
        self.tree = ttk.Treeview(aroot, columns=cols, show="headings", height=12)
        for c in cols:
            self.tree.heading(c, text=c)
            self.tree.column(c, width=120 if c != "diagnosis" else 260, anchor="w")
        self.tree.pack(fill="both", expand=True)

        self._refresh_analytics()

    def _set_feedback(self, text: str):
        self.feedback_text.configure(state="normal")
        self.feedback_text.delete("1.0", "end")
        self.feedback_text.insert("1.0", text)
        self.feedback_text.configure(state="disabled")

    # ----------------------------
    # Ontology chain loader (diagram match)
    # ----------------------------
    def _load_chain_from_ontology(self):
        try:
            if not self.rdf_path.exists():
                raise FileNotFoundError(f"ontology.rdf not found:\n{self.rdf_path}")

            self.onto = get_ontology(self.rdf_path.as_uri()).load()

            # 1) Student
            self.student = self.onto.search_one(iri="*sandeep")
            if not self.student:
                raise ValueError("Missing individual: sandeep (Student)")

            # 2) Student -> Feedback
            if not hasattr(self.student, "hasFeedback") or not self.student.hasFeedback:
                raise ValueError("Missing link: sandeep hasFeedback CorrectFeedback")
            self.feedback = self.student.hasFeedback[0]

            # 3) Feedback -> Answer
            if not hasattr(self.feedback, "feedbackForAnswer") or not self.feedback.feedbackForAnswer:
                raise ValueError("Missing link: CorrectFeedback feedbackForAnswer CorrectAnswer")
            self.answer = self.feedback.feedbackForAnswer[0]

            # 4) Answer -> Problem
            if not hasattr(self.answer, "answerForProblem") or not self.answer.answerForProblem:
                raise ValueError("Missing link: CorrectAnswer answerForProblem EasyMultiplicationProblem")
            self.problem = self.answer.answerForProblem[0]

            # 5) Problem -> Session
            if not hasattr(self.problem, "problemInSession") or not self.problem.problemInSession:
                raise ValueError("Missing link: EasyMultiplicationProblem problemInSession Session1")
            self.session = self.problem.problemInSession[0]

            # Pull metadata from ontology (optional)
            if hasattr(self.problem, "hasDifficultyLevel") and self.problem.hasDifficultyLevel:
                self._difficulty_from_ontology = str(self.problem.hasDifficultyLevel[0]).strip().lower()
            else:
                self._difficulty_from_ontology = "easy"

            if hasattr(self.feedback, "feedbackText") and self.feedback.feedbackText:
                self._correct_feedback_text = str(self.feedback.feedbackText[0]).strip()
            else:
                self._correct_feedback_text = "Well done! The answer is correct."

            self.meta_var.set(f"Student: {self.student.name} | Session: {self.session.name} | Ontology Difficulty: {self._difficulty_from_ontology.title()}")
            self.status_var.set("Ontology chain loaded ✅")

        except Exception as e:
            self.status_var.set("Ontology error ❌")
            messagebox.showerror("Ontology Error", str(e))
            self.destroy()

    def _save_ontology(self):
        # IMPORTANT: owlready2 expects a string path
        self.onto.save(file=str(self.rdf_path))

    def _reload(self):
        self._load_chain_from_ontology()
        self._next_question()
        self.status_var.set("Reloaded ✅")

    # ----------------------------
    # ITS logic: difficulty, diagnosis, hints, review
    # ----------------------------
    def _effective_difficulty(self) -> str:
        # override wins
        ov = (self.override_var.get() or "").strip().lower()
        if ov in {"easy", "medium", "hard"}:
            return ov

        # auto-adapt or use ontology difficulty
        if not self.auto_adapt_var.get():
            return self._difficulty_from_ontology

        # simple adaptive policy
        acc = self.model.accuracy
        streak = self.model.correct_streak
        if streak >= 4 and acc >= 80:
            return "hard"
        if streak >= 2 and acc >= 60:
            return "medium"
        return "easy"

    def _range_for_difficulty(self, d: str):
        if d == "easy":
            return 1, 12
        if d == "medium":
            return 3, 20
        if d == "hard":
            return 6, 99
        return 1, 12

    def _pick_review_multiplier(self) -> int:
        # choose the most-missed table, otherwise random 2..12
        if not self.model.mistakes_by_table:
            return random.randint(2, 12)
        # weighted choice by mistakes
        items = list(self.model.mistakes_by_table.items())
        items.sort(key=lambda x: x[1], reverse=True)
        top = items[:4]
        multipliers = [k for k, _ in top]
        weights = [self.model.mistakes_by_table[k] for k in multipliers]
        return random.choices(multipliers, weights=weights, k=1)[0]

    def _next_question(self):
        self.hint_step = 0
        self.question_started_at = time.time()

        mode = self.mode_var.get()
        d = self._effective_difficulty()

        lo, hi = self._range_for_difficulty(d)

        if mode == "Review Weak":
            self.b = self._pick_review_multiplier()
            self.a = random.randint(lo, min(hi, 12 if d == "easy" else hi))
        else:
            self.a = random.randint(lo, hi)
            self.b = random.randint(lo, hi)

        self.correct = self.a * self.b

        # optional: store operands in ontology if properties exist
        try:
            if hasattr(self.problem, "operandA"):
                self.problem.operandA = [self.a]
            if hasattr(self.problem, "operandB"):
                self.problem.operandB = [self.b]
            self._save_ontology()
        except Exception:
            # not fatal—still an ITS; ontology chain is still loaded
            pass

        self.question_var.set(f"{self.a} × {self.b} = ?   (Level: {d.title()} | Mode: {mode})")
        self._set_feedback("Enter your answer. Use Hint if needed.")
        self.answer_entry.delete(0, "end")
        self.answer_entry.focus_set()

        # timed mode: auto-next after 30s
        if mode == "Timed (30s)":
            self.after(30_000, self._timed_timeout)

        self._update_score_bar()
        self._refresh_analytics()
        self.status_var.set("New question ready.")

    def _timed_timeout(self):
        # Only trigger if we are still on the same question (not answered)
        if self.answer_entry.get().strip() == "":
            self._set_feedback(
                f"⏱️ Time up!\nCorrect answer: {self.correct}\n\n"
                f"Tip: Try using Hint next time or switch to Review Weak mode."
            )
            self.status_var.set("Timed out ⏱️")
            # Count as attempt? (common ITS choice: yes, but you can change)
            self.model.add_attempt(self.a, self.b, user=0, correct=self.correct, is_correct=False,
                                   diagnosis="Timed out (no answer)", elapsed_s=30.0)
            self._save_student_model()
            self._update_score_bar()
            self._refresh_analytics()

    def _diagnose_error(self, a: int, b: int, user: int, correct: int) -> str:
        # common “table confusion”: user equals a*(b±1) or (a±1)*b
        if user == a * (b + 1) or user == (a + 1) * b:
            return "Likely off-by-one (one extra repetition / table step)."
        if user == a * (b - 1) or user == (a - 1) * b:
            return "Likely missed one repetition / table step."
        # swapped with nearby multiplier (b±2) if small
        if b >= 2 and user == a * (b - 2):
            return "Looks like you used a smaller table (b-2)."
        if user == a * (b + 2):
            return "Looks like you used a larger table (b+2)."
        # near miss
        if abs(user - correct) <= max(2, a):
            return "Near miss: you are close—check arithmetic carefully."
        return "Guess/unknown pattern: review repeated addition meaning."

    def _progressive_hint(self) -> str:
        # 1) concept hint
        if self.hint_step == 1:
            return f"Hint 1 (Concept): {self.a} × {self.b} means adding {self.a} exactly {self.b} times."
        # 2) structure hint
        if self.hint_step == 2:
            if self.b <= 12:
                terms = " + ".join([str(self.a)] * self.b)
                return f"Hint 2 (Setup): Write it as repeated addition:\n{terms}"
            return f"Hint 2 (Setup): Add {self.a} a total of {self.b} times."
        # 3) partial computation
        if self.hint_step == 3:
            half = self.b // 2
            part = self.a * half
            return f"Hint 3 (Compute): {self.a} × {half} = {part}. Now add another {self.a} × {self.b - half}."
        return "Use Hint again for a stronger hint."

    def _hint(self):
        self.hint_step = min(3, self.hint_step + 1)
        self.model.hints_used += 1
        self._save_student_model()
        self._set_feedback(self._progressive_hint())
        self.status_var.set(f"Hint level {self.hint_step} shown 💡")
        self._refresh_analytics()

    def _detailed_solution(self, a: int, b: int, user: int, correct: int, diagnosis: str) -> str:
        diff = abs(correct - user)
        direction = "smaller" if user < correct else "bigger"
        # repeated addition explanation (limited length)
        if b <= 12:
            terms = " + ".join([str(a)] * b)
        else:
            terms = f"{a} added {b} times"

        return (
            f"❌ Incorrect\n"
            f"Your answer: {user}\n"
            f"Correct answer: {correct}\n\n"
            f"Diagnosis: {diagnosis}\n\n"
            f"Step-by-step solution:\n"
            f"1) Multiplication is repeated addition.\n"
            f"2) So the result is {correct}\n\n"
            f"Difference hint: your answer is {direction} by {diff}.\n"
            f"Tip: Use Hint for guided steps, or switch to 'Review Weak' mode."
        )

    def _check(self):
        txt = self.answer_entry.get().strip()
        if not txt:
            self._set_feedback("Please enter an answer.")
            return

        try:
            user = int(txt)
        except ValueError:
            self._set_feedback("Please enter a valid integer (digits only).")
            return

        elapsed = time.time() - self.question_started_at
        is_correct = (user == self.correct)
        diagnosis = "Correct." if is_correct else self._diagnose_error(self.a, self.b, user, self.correct)

        # store user's answer in Answer.hasValue if it exists
        try:
            if hasattr(self.answer, "hasValue"):
                self.answer.hasValue = [str(user)]
            self._save_ontology()
        except Exception:
            pass

        # update student model
        self.model.add_attempt(self.a, self.b, user=user, correct=self.correct, is_correct=is_correct,
                               diagnosis=diagnosis, elapsed_s=elapsed)

        # save model + update UI
        self._save_student_model()
        self._update_score_bar()
        self._refresh_analytics()

        if is_correct:
            self._set_feedback(f"✅ {self._correct_feedback_text}\n\n({self.a} × {self.b} = {self.correct})")
            self.status_var.set("Correct ✅")
            self.after(650, self._next_question)
        else:
            self._set_feedback(self._detailed_solution(self.a, self.b, user, self.correct, diagnosis))
            self.status_var.set("Incorrect ❌ (diagnosed + explained)")

    # ----------------------------
    # Analytics + persistence
    # ----------------------------
    def _update_score_bar(self):
        self.score_var.set(
            f"Score: {self.model.correct_attempts} / {self.model.total_attempts} | "
            f"Accuracy: {self.model.accuracy:.1f}% | "
            f"Streak: {self.model.correct_streak} (Best: {self.model.best_streak}) | "
            f"Hints used: {self.model.hints_used}"
        )

    def _refresh_analytics(self):
        # Summary text
        weak = sorted(self.model.mistakes_by_table.items(), key=lambda x: x[1], reverse=True)[:5]
        weak_txt = ", ".join([f"×{k} ({v} mistakes)" for k, v in weak]) if weak else "None yet"
        self.analytics_label.configure(
            text=(
                f"Student Model Summary\n"
                f"• Attempts: {self.model.total_attempts}\n"
                f"• Accuracy: {self.model.accuracy:.1f}%\n"
                f"• Current streak: {self.model.correct_streak} | Best streak: {self.model.best_streak}\n"
                f"• Weak tables: {weak_txt}\n"
                f"• Mode: {self.mode_var.get()} | Effective difficulty: {self._effective_difficulty().title()}\n"
            )
        )

        # Table
        for row in self.tree.get_children():
            self.tree.delete(row)

        for r in reversed(self.model.recent):
            q = f"{r['a']}×{r['b']}"
            self.tree.insert("", "end", values=(
                r["time"], q, r["user"], r["correct"], "✅" if r["ok"] else "❌", r["diagnosis"], r["elapsed_s"]
            ))

    def _load_student_model(self) -> StudentModel:
        try:
            if self.student_json_path.exists():
                data = json.loads(self.student_json_path.read_text(encoding="utf-8"))
                # ensure dict keys for mistakes are ints
                if "mistakes_by_table" in data and isinstance(data["mistakes_by_table"], dict):
                    data["mistakes_by_table"] = {int(k): int(v) for k, v in data["mistakes_by_table"].items()}
                return StudentModel(**data)
        except Exception:
            pass
        return StudentModel()

    def _save_student_model(self):
        self.model.auto_adapt = bool(self.auto_adapt_var.get())
        self.model.difficulty_override = (self.override_var.get() or "").strip().lower()
        self.student_json_path.write_text(json.dumps(asdict(self.model), indent=2), encoding="utf-8")

    def _reset_model(self):
        if not messagebox.askyesno("Reset", "Reset the student model (analytics, streaks, mistakes)?"):
            return
        self.model = StudentModel()
        self.auto_adapt_var.set(True)
        self.override_var.set("")
        self._save_student_model()
        self._update_score_bar()
        self._refresh_analytics()
        self._set_feedback("Student model reset ✅")
        self.status_var.set("Reset ✅")
        self._next_question()

    def _export_csv(self):
        # Export recent history to CSV
        try:
            path = filedialog.asksaveasfilename(
                title="Save CSV",
                defaultextension=".csv",
                initialfile="session_log.csv",
                filetypes=[("CSV files", "*.csv")],
            )
            if not path:
                return

            with open(path, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(
                    f,
                    fieldnames=["time", "a", "b", "user", "correct", "ok", "diagnosis", "elapsed_s"],
                )
                writer.writeheader()
                for r in self.model.recent:
                    writer.writerow(r)

            self.status_var.set("CSV exported ✅")
            messagebox.showinfo("Export", "Session log exported successfully.")
        except Exception as e:
            messagebox.showerror("Export Error", str(e))

    # ----------------------------
    # Run
    # ----------------------------
if __name__ == "__main__":
    MultiplicationITS().mainloop()
