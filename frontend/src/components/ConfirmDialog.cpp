#include "ConfirmDialog.h"

#include "Modal.h"
#include "core/Dom.h"

using emscripten::val;

namespace argus::components {

void confirmDialog(const ConfirmOptions &opts, std::function<void()> onConfirm)
{
    ModalHandle modal = openModal(opts.title, "", "modal-card--sm");
    dom::addClass(modal.body, "modal-card__body-plain");

    val message = dom::createEl("p", "modal-card__message");
    dom::setText(message, opts.message);
    dom::appendChild(modal.body, message);

    val cancelBtn = dom::createEl("button", "btn btn--ghost");
    dom::setText(cancelBtn, opts.cancelLabel);
    dom::on(cancelBtn, "click", [overlay = modal.overlay](val) mutable { closeModal(overlay); });

    val confirmBtn = dom::createEl("button", std::string("btn ") + (opts.danger ? "btn--danger" : "btn--primary"));
    dom::setText(confirmBtn, opts.confirmLabel);
    dom::on(confirmBtn, "click", [overlay = modal.overlay, onConfirm](val) mutable {
        closeModal(overlay);
        onConfirm();
    });

    dom::appendChild(modal.footer, cancelBtn);
    dom::appendChild(modal.footer, confirmBtn);
}

}  // namespace argus::components
