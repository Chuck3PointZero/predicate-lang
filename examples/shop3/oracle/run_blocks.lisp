;;; Driver written for this port: runs SHOP3's own blocks-normal domain (examples/blocks/block2.lisp, read
;;; from the clone, not copied) on the generated problems and prints the plans and SHOP3's Totals.
;;;   sbcl --noinform --non-interactive --load run_blocks.lisp 2>/dev/null > blocks-4.3.1.txt
(require :asdf)
(asdf:initialize-source-registry
 '(:source-registry (:tree "/home/user/lisp/") (:tree "/home/user/shop-planner/shop3/") :inherit-configuration))
(handler-bind ((warning #'muffle-warning)) (asdf:load-system :shop3))
(in-package :shop-user)
(setf shop:*define-silently* t *print-pretty* nil)
(defparameter *here* (directory-namestring *load-truename*))
(let ((*standard-output* (make-broadcast-stream)))
  (load "/home/user/shop-planner/shop3/shop3/examples/blocks/block2.lisp")
  (load (merge-pathnames "blocks-cases.lisp" *here*))
  (load "/home/user/shop-planner/shop3/shop3/examples/blocks/problem100.lisp"))

(defun fmt-plan (p)
  (let ((ops (loop for (op cost) on p by #'cddr
                   unless (internal-operator-p (first op)) collect op))
        (cost (loop for (op cost) on p by #'cddr sum cost)))
    (format nil "~a | ~{~(~{~a~^ ~}~)~^ ; ~}" cost ops)))

(defun totals-row (text)
  (let* ((i (search "Totals:" text)))
    (if (not i) "none"
        (let* ((j (position #\Newline text :start i))
               (k (position #\Newline text :start (1+ j))))
          (string-trim " " (subseq text (1+ j) k))))))

(defun run-case (name &key (which :first))
  (let ((out (make-string-output-stream)) plans (err nil))
    (handler-case (let ((*standard-output* out))
                    (setf plans (find-plans name :which which :verbose :stats)))
      (error (e) (setf err (substitute #\Space #\Newline (princ-to-string e)))))
    (format t "CASE ~(~a~) ~(~a~) -~%" name which)
    (if err (format t "ERROR ~a~%" err)
        (progn (format t "STATS ~a~%" (totals-row (get-output-stream-string out)))
               (format t "PLANS ~a~%" (length plans))
               (dolist (p plans) (format t "PLAN ~a~%" (fmt-plan p)))))))

(dolist (c '(bw_3_1 bw_4_1 bw_5_1 bw_5_2 bw_6_1 bw_6_2 bw_7_1 bw_8_1 bw_8_2 bw_10_1 bw_10_2 bw_12_1
             bw_15_1 bw_15_2 bw_20_1 bw_20_2 bw_30_1 bw_ran_100_1))
  (run-case c :which :first))
