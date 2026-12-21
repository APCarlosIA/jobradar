(() => {
  'use strict';

  document.addEventListener('DOMContentLoaded', () => {
    // Estado de carga en formularios con data-loading-text (dashboard)
    document.querySelectorAll('form[data-loading-text]').forEach((form) => {
      form.addEventListener('submit', () => {
        const btn = form.querySelector('button[type="submit"]');
        if (btn) {
          btn.disabled = true;
          btn.textContent = form.dataset.loadingText || 'Procesando...';
          btn.classList.add('opacity-70', 'cursor-wait');
        }
      });
    });

    // Confirmación declarativa para formularios destructivos (gaps)
    document.querySelectorAll('form[data-confirm]').forEach((form) => {
      form.addEventListener('submit', (ev) => {
        const message = form.dataset.confirm || '¿Confirmar acción?';
        if (!window.confirm(message)) {
          ev.preventDefault();
        }
      });
    });

    // Botones de copiar al portapapeles (job_detail)
    document.querySelectorAll('button[data-copy-target]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const el = document.getElementById(btn.dataset.copyTarget);
        if (!el) return;
        try {
          await navigator.clipboard.writeText(el.textContent || '');
          const prev = btn.textContent;
          btn.textContent = 'Copiado';
          window.setTimeout(() => {
            btn.textContent = prev;
          }, 1500);
        } catch (_err) {
          // Ignorar si el navegador bloquea el portapapeles
        }
      });
    });

    // Estado de carga al generar documentos de candidatura (job_detail)
    const docForm = document.getElementById('doc-gen-form');
    if (docForm) {
      docForm.addEventListener('submit', (ev) => {
        const submitter = ev.submitter;
        if (submitter) {
          submitter.textContent = 'Generando...';
          submitter.classList.add('opacity-70', 'cursor-wait');
        }
      });
    }

    // Estado de carga al generar propuestas de proyectos (gaps)
    const genForm = document.getElementById('project-gen-form');
    const genBtn = document.getElementById('project-gen-btn');
    if (genForm && genBtn) {
      genForm.addEventListener('submit', () => {
        genBtn.disabled = true;
        genBtn.textContent = 'Generando con IA...';
        genBtn.classList.add('opacity-70', 'cursor-wait');
      });
    }
  });
})();
