/* global showdown */

$(function () {
  const container = $('#main .container');
  const converter = new showdown.Converter({
    simpleLineBreaks: true,
  });
  const nf = new Intl.NumberFormat('en');
  let inProgress = false;

  function validateForm() {
    const $form = $('#send-message');

    const isValidType =
      $form.find('.message-type [type=checkbox]:checked').length > 0;

    const isValidSubject = $form.find('[name=subject]').val();
    const isValidBody = $form.find('#body').val();

    const isValidRole =
      $form.find('.user-roles [type=checkbox]:checked').length > 0;

    const isLocaleToggleChecked = $form
      .find('[name=locale_toggle]')
      .is(':checked');
    const localeValue = $form.find('[name=locales]').val();

    const isValidLocale = !isLocaleToggleChecked || localeValue.length > 0;

    const isProjectToggleChecked = $form
      .find('[name=project_toggle]')
      .is(':checked');
    const projectValue = $form.find('[name=projects]').val();

    const isValidProject = !isProjectToggleChecked || projectValue.length > 0;

    const isValidTranslationMinimum = $form
      .find('[name=translation_minimum]')[0]
      .checkValidity();
    const isValidTranslationMaximum = $form
      .find('[name=translation_maximum]')[0]
      .checkValidity();
    const isValidReviewMinimum = $form
      .find('[name=review_minimum]')[0]
      .checkValidity();
    const isValidReviewMaximum = $form
      .find('[name=review_maximum]')[0]
      .checkValidity();

    $form.find('.errors').css('visibility', 'hidden');

    function showErrorIfNotValid(isValid, selector) {
      if (!isValid) {
        $form.find(selector).find('.errors').css('visibility', 'visible');
      }
    }

    showErrorIfNotValid(isValidType, '.message-type');
    showErrorIfNotValid(isValidSubject, '.subject');
    showErrorIfNotValid(isValidBody, '.body');
    showErrorIfNotValid(isValidRole, '.user-roles');
    showErrorIfNotValid(isValidLocale, '.locale');
    showErrorIfNotValid(isValidProject, '.project');
    showErrorIfNotValid(
      isValidTranslationMinimum,
      '.submitted-translations .minimum',
    );
    showErrorIfNotValid(
      isValidTranslationMaximum,
      '.submitted-translations .maximum',
    );
    showErrorIfNotValid(isValidReviewMinimum, '.preformed-reviews .minimum');
    showErrorIfNotValid(isValidReviewMaximum, '.preformed-reviews .maximum');

    return (
      isValidType &&
      isValidSubject &&
      isValidBody &&
      isValidRole &&
      isValidLocale &&
      isValidProject &&
      isValidTranslationMinimum &&
      isValidTranslationMaximum &&
      isValidReviewMinimum &&
      isValidReviewMaximum
    );
  }

  function fetchRecipients() {
    $('#review .controls .fetching').show();
    $('#review .controls .fetch-again').hide();
    $('#review .controls .send.active')
      .hide()
      .removeClass('disabled')
      .find('.value')
      .html('');

    $.ajax({
      url: '/messaging/ajax/fetch-recipients/',
      type: 'POST',
      data: $('#send-message').serialize(),
      success: function (data) {
        const count = nf.format(data.recipients.length);
        $('#review .controls .send.active')
          .show()
          .toggleClass('disabled', !data.recipients.length)
          .find('.value')
          .html(count);
        $('#compose [name=recipient_ids]').val(data.recipients);
      },
      error: function () {
        Pontoon.endLoader('Fetching recipients failed.', 'error');
        $('#review .controls .fetch-again').show();
      },
      complete: function () {
        $('#review .controls .fetching').hide();
      },
    });
  }

  function updateReviewPanel() {
    const $form = $('#send-message');

    function updateMultipleItemSelector(source, target, item, toggle) {
      const allItems = !$(`${source}.available li:not(.no-match)`).length;
      const selectedItems = $(`${source}.selected li:not(.no-match)`)
        .map(function () {
          return $(this).find(item).text();
        })
        .get();
      const itemsDisplay = allItems ? 'All' : selectedItems.join(', ');

      const isToggleChecked = $form.find(toggle).is(':checked');

      $(`#review ${target} .value`).html(itemsDisplay);
      $(`#review ${target}`).toggle(
        selectedItems.length > 0 && isToggleChecked,
      );
    }

    function updateFields(filter, toggle) {
      let show = false;
      const isToggleChecked = $form.find(toggle).is(':checked');
      $(`#compose ${filter} > div`).each(function () {
        const className = $(this).attr('class');
        const values = [];

        $(this)
          .find('.field')
          .each(function () {
            const label = $(this).find('label').text();
            let value = $(this).find('input').val().trim();
            if (value) {
              if (className === 'date') {
                // Convert date to the format used in the input field
                // and set timezone to UTC to prevent shifts by a day
                // when using the local timezone.
                value = new Date(value).toLocaleDateString(undefined, {
                  timeZone: 'UTC',
                });
              }
              values.push(`${label}: ${value}`);
              show = true;
            }
          });

        $(`#review ${filter} .value`).html(values.join(', '));
      });
      $(`#review ${filter}`).toggle(show && isToggleChecked);
    }

    // Update hidden textarea with the HTML content to be sent to backend
    const bodyValue = $('#body').val();
    const html = converter.makeHtml(bodyValue);
    $('#compose [name=body]').val(html);

    fetchRecipients();

    // Subject
    $('#review .subject .value').html($('#id_subject').val());

    // Body
    $('#review .body .value').html(html);

    // User roles
    const userRoles = $('#compose .user-roles .enabled')
      .map(function () {
        return $(this).find('.label').text();
      })
      .get();
    $('#review .user-roles .value').html(userRoles.join(', '));

    // Locales
    updateMultipleItemSelector(
      '.locale .item',
      '.locales',
      '.code',
      '[name="locale_toggle"]',
    );

    // Projects
    updateMultipleItemSelector(
      '.project .item',
      '.projects',
      '.item',
      '[name="project_toggle"]',
    );

    // Submitted translations
    updateFields('.submitted-translations', '[name="translation_toggle"]');

    // Performed reviews
    updateFields('.performed-reviews', '[name="review_toggle"]');

    // Last login
    updateFields('.last-login', '[name="login_toggle"]');

    // Message types
    let messageTypes = $('.message-type .enabled')
      .map(function () {
        return $(this).find('.label').text();
      })
      .get();
    const isTransactional = messageTypes.includes('Transactional');
    if (isTransactional) {
      messageTypes.push('Transactional Email');
      messageTypes = messageTypes.filter(
        (item) => item !== 'Email' && item !== 'Transactional',
      );
    }
    $('#review .message-type .value').html(
      `The message will be sent as ${messageTypes.join(' and ')}.`,
    );
    $('#review .message-type .transactional').toggle(isTransactional);
  }

  function loadPanelContent(path) {
    if (inProgress) {
      inProgress.abort();
    }

    const panel = container.find('.right-column');
    const relative_path = path.split('/messaging/')[1];
    const isSentPage = relative_path === 'sent/';
    const menu_path = isSentPage ? '/messaging/sent/' : '/messaging/';

    // Update menu selected state
    container
      .find(`.left-column a[href="${menu_path}"]`)
      .parents('li')
      .addClass('selected')
      .siblings()
      .removeClass('selected');

    panel.empty();

    inProgress = $.ajax({
      url: `/messaging/ajax/${relative_path}`,
      success: function (data) {
        panel.append(data);

        if (isSentPage) {
          // Dissolve new message state
          setTimeout(function () {
            container.find('.message.new').removeClass('new');
          }, 1000);
        } else {
          container
            .find('.collapsible input:checked')
            .closest('.collapsible')
            .addClass('open')
            .next('.collapsible-content')
            .show();
          container
            .find('.check-box.transactional')
            .toggle(container.find('.check-box.email input').is(':checked'));

          if (relative_path) {
            // Convert body content from HTML to markdown
            const html = $('#compose [name=body]').val();
            const markdown = converter.makeMarkdown(html);
            $('#body').val(markdown);
          }
        }
      },
      error: function (error) {
        if (error.status === 0 && error.statusText !== 'abort') {
          const message = $('<p>', {
            class: 'no-results',
            html: 'Oops, something went wrong.',
          });

          panel.append(message);
        }
      },
    });
  }

  // Load panel content on page load
  loadPanelContent(window.location.pathname);

  // Load panel content on history change
  window.onpopstate = function () {
    loadPanelContent(window.location.pathname);
  };

  // Load panel content on menu click
  container.on(
    'click',
    '.left-column a, .right-column .use-as-template',
    function (e) {
      // Keep default middle-, shift-, control- and command-click behaviour
      if (e.which === 2 || e.metaKey || e.shiftKey || e.ctrlKey) {
        return;
      }

      e.preventDefault();

      const path = $(this).attr('href');
      loadPanelContent(path);
      window.history.pushState({}, '', path);
    },
  );

  // Toggle check box
  container.on('change', '.check-box input', function () {
    const self = $(this).closest('.check-box');
    self.toggleClass('enabled', this.checked);

    // Toggle Transactional check box
    if (self.is('.email')) {
      const transactional = $('.check-box.transactional');
      transactional.toggle(this.checked);

      // Disable Transactional check box if Email gets disabled
      if (!this.checked) {
        transactional
          .removeClass('enabled')
          .find('input')
          .prop('checked', false);
      }
    }
  });

  // Toggle between Edit and Review mode
  container.on('click', '.controls .toggle.button', function (e) {
    e.preventDefault();

    // Validate form
    if ($(this).is('.review')) {
      const isValidForm = validateForm();

      if (!isValidForm) {
        // Scroll to the first visible error
        const visibleErrors = $('#send-message .errors').filter(function () {
          return $(this).css('visibility') === 'visible';
        });
        if (visibleErrors.length) {
          $([document.documentElement, document.body]).animate(
            {
              scrollTop: visibleErrors.first().parent().offset().top,
            },
            400,
          );
        }
        return;
      }

      updateReviewPanel();
    }

    $($(this).data('target')).show().siblings().hide();

    // Scroll to the top
    window.scrollTo(0, 0);
  });

  // Fetch recipients again
  container.on('click', '.controls .fetch-again', function (e) {
    e.preventDefault();
    fetchRecipients();
  });

  // Send message
  container.on('click', '.controls .send.button', function (e) {
    e.preventDefault();

    const $form = $('#send-message');
    const sendToMyself = $(this).is('.to-myself');
    const button = $(this);

    if (button.is('.sending')) {
      return;
    }

    button.addClass('sending');

    // Distinguish between Send and Send to myself
    $('#id_send_to_myself').prop('checked', sendToMyself);

    // Submit form
    $.ajax({
      url: $form.prop('action'),
      type: $form.prop('method'),
      data: $form.serialize(),
      success: function () {
        Pontoon.endLoader('Message sent.');
        if (!sendToMyself) {
          const count = container.find('.left-column .sent .count');
          // Update count in the menu
          count.html(parseInt(count.html(), 10) + 1);
          // Load Sent panel
          count.parents('a').click();
        }
      },
      error: function () {
        Pontoon.endLoader('Oops, something went wrong.', 'error');
      },
      complete: function () {
        button.removeClass('sending');
      },
    });
  });

  // Expand a filter while it's checked. Not on click: a click on the label
  // also clicks the check box, so the filter would expand and collapse.
  container.on('change', '.collapsible input', function () {
    const collapsible = $(this).closest('.collapsible');
    const content = collapsible.next('.collapsible-content');
    if (this.checked) {
      content.slideDown();
    } else {
      content.slideUp();
    }
    collapsible.toggleClass('open', this.checked);
  });
});
