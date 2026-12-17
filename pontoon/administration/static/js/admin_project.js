$(function () {
  const self = Pontoon;

  // Before submitting the form
  $('#admin-form').submit(function () {
    // Update locales
    const locales = [
      {
        selector: '.admin-team-selector .locale.selected',
        input: $('#id_locales'),
      },
      {
        selector: '.admin-team-selector .locale.readonly',
        input: $('#id_locales_readonly'),
      },
    ];

    locales.forEach(function (type) {
      const ids = $(type.selector)
        .find('li[data-id]')
        .map(function () {
          return $(this).data('id');
        })
        .get();
      type.input.val(ids);
    });

    // Update form action
    let slug = $('#id_slug').val();
    if (slug.length > 0) {
      slug += '/';
    }
    $('#admin-form').attr(
      'action',
      $('#admin-form').attr('action').split('/projects/')[0] +
        '/projects/' +
        slug,
    );
  });

  // Submit form with Enter (keyCode === 13)
  $('html')
    .unbind('keydown.pontoon')
    .bind('keydown.pontoon', function (e) {
      if (
        $('input[type=text]:focus').length > 0 ||
        $('input[type=url]:focus').length > 0
      ) {
        const key = e.keyCode || e.which;
        if (key === 13) {
          // A short delay to allow digest of autocomplete before submit
          setTimeout(function () {
            $('#admin-form').submit();
          }, 1);
          return false;
        }
      }
    });

  // Submit form with button
  $('.save').click(function (e) {
    e.preventDefault();
    $('#admin-form').submit();
  });

  // Manually sync or pretranslate project
  function runNow(button, action, started, failed) {
    if (button.is('.in-progress')) {
      return;
    }
    button.addClass('in-progress').find('.fas').addClass('fa-spin');

    const slug = $('#id_slug').val();
    $.ajax({
      url: `/admin/projects/${slug}/${action}/`,
      success: function () {
        Pontoon.endLoader(started);
      },
      error: function () {
        Pontoon.endLoader(failed, 'error');
      },
      complete: function () {
        setTimeout(function () {
          button.removeClass('in-progress').find('.fas').removeClass('fa-spin');
        }, 1000);
      },
    });
  }

  $('.sync').click(function (e) {
    e.preventDefault();
    runNow($(this), 'sync', 'Sync started.', 'Unable to sync the project.');
  });

  $('.pretranslate').click(function (e) {
    e.preventDefault();
    runNow(
      $(this),
      'pretranslate',
      'Pretranslation started.',
      'Unable to pretranslate the project.',
    );
  });

  // Suggest slugified name for new projects
  $('#id_name').blur(function () {
    if ($('input[name=pk]').length > 0 || !$('#id_name').val()) {
      return;
    }
    $('#id_slug').attr('placeholder', 'Retrieving...');
    $.ajax({
      url: '/admin/get-slug/',
      data: {
        name: $('#id_name').val(),
      },
      success: function (data) {
        const value = data === 'error' ? '' : data;
        $('#id_slug').val(value);
      },
      error: function () {
        $('#id_slug').attr('placeholder', '');
      },
    });
  });

  // Suggest slugified name for tags
  $('body').on('blur', '[id^=id_tags-][id$=-name]', function () {
    const target = $('input#' + $(this).attr('id').replace('-name', '-slug'));
    const $this = this;
    if (target.val() || !$(this).val()) {
      return;
    }
    target.attr('placeholder', 'Retrieving...');
    $.ajax({
      url: '/admin/get-slug/',
      data: {
        name: $($this).val(),
      },
      success: function (data) {
        const value = data === 'error' ? '' : data;
        target.val(value);
        target.attr('placeholder', '');
      },
      error: function () {
        target.attr('placeholder', '');
      },
    });
  });

  const setLocalesInput = $('#id_set_locales_from_repo');
  const configFileInput = $('#id_configuration_file');
  function setLocalesUpdate() {
    const configFile = configFileInput.val();
    $('[data-input=id_set_locales_from_repo] button[value=true]').text(
      configFile ? 'Configuration file' : 'Repository',
    );

    const setLocalesFromRepo = setLocalesInput.val() === 'true';
    const trDiv = $('#translated_resources_from_repo');
    const locales = $('.locales, .copy-locales');
    if (setLocalesFromRepo) {
      trDiv.toggle(!configFile);
      locales.hide();
    } else {
      trDiv.hide();
      locales.show();
    }
  }
  setLocalesInput.on('change', setLocalesUpdate);
  configFileInput.on('change', setLocalesUpdate);
  setLocalesUpdate();

  self.NProgressUnbind();

  // Set locales to existing projects to be copied to the current project
  $.ajax({
    url: '/admin/get-project-locales/',
    success: function (data) {
      $('.copy-locales li:not(.no-match)').each(function () {
        const locales = data[$(this).text().trim()];
        if (locales) {
          $(this).data('locales', locales);
        }
      });
    },
  });

  self.NProgressBind();

  // Copy locales from another project
  $('.copy-locales li:not(.no-match)').on('click', function () {
    const projectLocales = $(this).data('locales');
    if (!projectLocales) {
      return;
    }

    $('.readonly .move-all').click();
    $('.selected .move-all.left').click();

    $(projectLocales).each(function (i, id) {
      $('.locale.select:first')
        .find('[data-id=' + id + ']')
        .click();
    });
  });

  // Suggest public repository website URL
  $('body').on('blur', '.repo input', function () {
    const val = $(this)
      .val()
      .replace(/\.git$/, '')
      .replace('git@github.com:', 'https://github.com/')
      .replace('ssh://', 'https://');

    $(this).parents('.repository').find('.website-wrapper input').val(val);
  });

  function setInput(widget, value) {
    const input = widget.data('input');
    $('#' + input)
      .val(value)
      .trigger('change');
    $(`.admin-switch input[data-input="${input}"]`).each(function () {
      const on = $(this).attr('data-on') === value;
      $(this).prop('checked', on).parent().toggleClass('enabled', on);
    });
    $(`.admin-toggle[data-input="${input}"] button`).each(function () {
      $(this).toggleClass('active', $(this).val() === value);
    });
    $(`.admin-stars[data-input="${input}"] button`).each(function () {
      $(this).toggleClass('active', value !== '' && +$(this).val() <= +value);
    });
  }

  $('body').on('click', '.admin-toggle button', function (e) {
    e.preventDefault();
    setInput($(this).parent(), $(this).val());
  });

  $('body').on('change', '.admin-switch input', function () {
    setInput($(this), $(this).attr(this.checked ? 'data-on' : 'data-off'));
  });

  $('body').on(
    'click',
    '.admin-select[data-input] li[data-value]',
    function () {
      const select = $(this).parents('.admin-select');
      $(this).addClass('selected').siblings().removeClass('selected');
      select.find('.selector .label').text($(this).text().trim());
      setInput(select, $(this).data('value'));
    },
  );

  $('body').on('click', '.admin-stars button', function (e) {
    e.preventDefault();
    const stars = $(this).parent();
    const cleared =
      stars.is('[data-clearable]') &&
      $(this).is('.active') &&
      !$(this).next().is('.active');
    setInput(stars, cleared ? '' : $(this).val());
  });

  // Mark repository for deletion
  function markRepoDeleted(button, deleted) {
    button.next().prop('checked', deleted);
    button.attr('title', deleted ? 'Undo delete' : 'Delete');
    button.parents('.repository').toggleClass('delete', deleted);
  }
  $('body').on('click', '.delete-repo', function (e) {
    e.preventDefault();
    markRepoDeleted($(this), !$(this).next().prop('checked'));
  });
  $('.repository .delete-repo').each(function () {
    markRepoDeleted($(this), $(this).next().prop('checked'));
  });

  // Delete inline form item (e.g. external resource)
  $('body').on('click.pontoon', '.delete-inline', function (e) {
    e.preventDefault();
    $(this).parents('.inline').toggleClass('delete');
    $(this).next().prop('checked', !$(this).next().prop('checked'));
  });
  $('.inline [checked]').click().prev().click();

  // Add inline form item (e.g. external resource)
  const count = {
    externalresource: $('.externalresource:last').data('count'),
    tag: $('.tag:last').data('count'),
  };
  $('.add-inline').click(function (e) {
    e.preventDefault();

    const type = $(this).data('type');
    const form = $('.' + type + ':last')
      .html()
      .replace(/__prefix__/g, count[type]);

    $('.' + type + ':last').before(
      '<div class="' + type + ' inline controls clearfix">' + form + '</div>',
    );
    count[type]++;

    $('#id_' + type + '_set-TOTAL_FORMS').val(count[type]);
  });

  // Toggle branch input
  function toggleBranchInput(element) {
    $(element)
      .parents('.repository')
      .toggleClass('git', $(element).val() === 'git');
  }
  // On select change
  $('body').on('change', '.repository .type-wrapper input', function () {
    toggleBranchInput(this);
  });
  // On page load
  $('.repository .type-wrapper input').each(function () {
    toggleBranchInput(this);
  });

  // Add repo
  const $totalForms = $('#id_repositories-TOTAL_FORMS');
  $('.add-repo').click(function (e) {
    e.preventDefault();
    const count = parseInt($totalForms.val(), 10);

    const $emptyForm = $('.repository-empty');
    const form = $emptyForm.html().replace(/__prefix__/g, count);
    $('.repository:last').after(
      '<div class="repository clearfix">' + form + '</div>',
    );

    toggleBranchInput($('.repository:last').find('.type-wrapper input'));

    $totalForms.val(count + 1);
  });

  // Toggle tag resource selector
  $('body').on('click', '.button.manage-resources', function (e) {
    e.preventDefault();

    $(this).toggleClass('active');
    $(this)
      .parents('.tag.inline')
      .find('.multiple-item-selector')
      .toggleClass('opened');
  });
});
