// "Do you really know it?" A 10-question skill test before a skill goes on your resume.
// The AI writes the questions; the server keeps the answer key and marks the test, so the browser never sees the answers.
import { post } from './api.js';
import { h, icon, toast, busy, openDialog, closeDialog } from './dom.js';

// onDone(response) runs after a marked test: { result, skill, extraSkills, live, skillTests, readiness }.
export function openQuiz({ reportId, skill, previous, onDone }) {
  const body = h('div', { class: 'quiz', 'aria-live': 'polite' });
  const dlg = openDialog(body, { wide: true });
  dlg.setAttribute('aria-labelledby', 'quiz-title');

  const intro = () => {
    const start = h('button', { class: 'btn btn-primary btn-lg', type: 'button' }, 'Start the test', icon('i-arrow'));
    start.addEventListener('click', async () => {
      busy(start, true, 'Preparing your test\u2026');
      try { run((await post(`/api/reports/${encodeURIComponent(reportId)}/quiz`, { skill })).quiz); }
      catch (ex) { toast(ex.message, true); busy(start, false); }
    });
    body.replaceChildren(
      h('span', { class: 'chip chip-brand', text: 'Skill test' }),
      h('h2', { id: 'quiz-title', text: `How well do you know ${skill}?` }),
      h('p', { class: 'sub', text: 'Answer 10 short questions before we add this skill to your resume. It helps you see what you really know, and interviewers will ask about it.' }),
      h('ul', { class: 'quiz-facts' },
        h('li', {}, icon('i-check'), '10 multiple-choice questions, from easy to harder'),
        h('li', {}, icon('i-check'), 'Get 7 or more right and the skill is added to your resume as one you proved'),
        h('li', {}, icon('i-check'), 'No time limit. You can go back and change an answer before you submit'),
        h('li', {}, icon('i-check'), 'Not passed yet? The skill stays in your learning path and you can try a new test')),
      previous ? h('p', { class: 'src-note', text: `Your best try so far: ${previous.right} of ${previous.total}${previous.passed ? ' (passed)' : ''}.` }) : null,
      h('div', { class: 'form-actions' }, h('button', { class: 'btn btn-quiet', type: 'button', onclick: () => closeDialog() }, 'Not now'), start));
    start.focus();
  };

  const run = quiz => {
    const answers = quiz.questions.map(() => null);
    let i = 0;
    const draw = () => {
      const q = quiz.questions[i], last = i === quiz.questions.length - 1;
      const opts = q.options.map((o, k) => h('button', { class: 'opt quiz-opt', type: 'button', 'aria-pressed': String(answers[i] === k), onclick: () => {
        answers[i] = k;
        opts.forEach((b, j) => b.setAttribute('aria-pressed', String(j === k)));
        next.disabled = false;
      } }, h('b', { class: 'quiz-letter', text: 'ABCD'[k] }), h('span', { text: o })));
      const next = h('button', { class: 'btn btn-primary', type: 'button', disabled: answers[i] == null && !last }, last ? 'Submit answers' : 'Next', icon('i-arrow'));
      next.addEventListener('click', () => { if (last) submit(next); else { i += 1; draw(); } });
      const back = h('button', { class: 'btn btn-glass', type: 'button', disabled: i === 0, onclick: () => { i -= 1; draw(); } }, 'Back');
      const answered = answers.filter(a => a != null).length;
      body.replaceChildren(
        h('p', { class: 'q-count tnum', text: `${quiz.skill} \u00b7 question ${i + 1} of ${quiz.questions.length} \u00b7 ${answered} answered` }),
        h('div', { class: 'q-progress', 'aria-hidden': 'true' }, h('i', { style: { width: `${((i + 1) / quiz.questions.length) * 100}%` } })),
        h('h2', { id: 'quiz-title', class: 'q-title', tabindex: '-1', text: q.question }),
        h('div', { class: 'quiz-opts', role: 'group', 'aria-label': 'Pick one answer' }, opts),
        h('div', { class: 'form-actions' }, back, next));
      body.querySelector('.q-title').focus({ preventScroll: true });
    };
    const submit = async btn => {
      const missing = answers.filter(a => a == null).length;
      if (missing && !btn.dataset.sure) {
        btn.dataset.sure = '1';
        toast(`${missing} question${missing === 1 ? ' is' : 's are'} not answered and will count as wrong. Press Submit again to finish.`, true);
        return;
      }
      busy(btn, true, 'Marking\u2026');
      try {
        const d = await post(`/api/reports/${encodeURIComponent(reportId)}/quiz/${encodeURIComponent(quiz.id)}`, { answers });
        result(d);
        onDone?.(d);
      } catch (ex) { toast(ex.message, true); busy(btn, false); }
    };
    draw();
  };

  const result = d => {
    const r = d.result;
    const review = h('details', { class: 'quiz-review' }, h('summary', { text: 'See every question and the right answers' }),
      h('ol', {}, r.review.map(x => h('li', { class: x.ok ? 'ok' : 'bad' },
        h('b', { text: x.question }),
        h('p', {}, h('span', { class: `chip ${x.ok ? 'chip-met' : 'chip-miss'}`, text: x.ok ? 'Right' : 'Not right' }),
          ` Your answer: ${x.picked == null ? 'none' : x.options[x.picked]}`),
        x.ok ? null : h('p', { text: `Right answer: ${x.options[x.correct]}` }),
        x.explain ? h('p', { class: 'muted', text: x.explain }) : null))));
    const again = h('button', { class: 'btn btn-glass', type: 'button', onclick: intro }, 'Try a new test');
    body.replaceChildren(
      h('div', { class: `quiz-score ${r.passed ? 'pass' : 'fail'}` },
        h('strong', { class: 'tnum', text: `${r.right} / ${r.total}` }),
        h('span', { text: r.passed ? 'Passed' : `Not yet: you need ${r.pass}` })),
      h('h2', { id: 'quiz-title', text: r.passed ? `Well done. ${d.skill} is now on your resume.` : `${d.skill} is not added yet` }),
      h('p', { class: 'sub', text: r.passed
        ? 'It shows in your Dream CV under Additional Skills and counts as a skill you proved. Be ready to talk about it in the interview.'
        : 'Nothing was added. It stays in your learning path: study the questions you missed, then try a new test.' }),
      review,
      h('div', { class: 'form-actions' }, r.passed ? h('span', {}) : again,
        h('button', { class: 'btn btn-primary', type: 'button', onclick: () => closeDialog() }, r.passed ? 'Done' : 'Close')));
  };

  intro();
}
