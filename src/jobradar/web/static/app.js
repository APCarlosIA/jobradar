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

    // Volver a la lista con los filtros que tenía
    if (document.getElementById('jobs-container')) {
      const remember = () => {
        const qs = new URLSearchParams(window.location.search);
        qs.delete('msg');
        sessionStorage.setItem('jobs-qs', qs.toString());
      };
      remember();
      document.body.addEventListener('htmx:replacedInHistory', remember);
    }
    const back = document.querySelector('a[data-back-to-list]');
    const lastList = sessionStorage.getItem('jobs-qs');
    if (back && lastList) back.href = `/?${lastList}`;

    // Resultado de cada petición de la lista: guardar un estado o filtrar
    document.body.addEventListener('htmx:afterRequest', (ev) => {
      const { elt, successful, target } = ev.detail;
      if (elt.matches('select[data-saved]')) {
        const note = elt.parentElement.querySelector('[role="status"]');
        if (successful) {
          elt.dataset.saved = ev.detail.requestConfig.parameters.kanban_status;
          note.textContent = 'Guardado';
          window.setTimeout(() => { note.textContent = ''; }, 2500);
        } else {
          elt.value = elt.dataset.saved;
          note.textContent = 'No se ha guardado. Prueba otra vez.';
        }
        note.classList.toggle('text-alert', !successful);
      } else if (target && target.id === 'jobs-container') {
        document.getElementById('jobs-error').hidden = successful;
      }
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
