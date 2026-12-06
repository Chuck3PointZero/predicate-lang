;;; Driver written for this port: runs SHOP3's own logistics domain and problems (examples/logistic/, read
;;; from the clone, not copied) and prints the plans and SHOP3's Totals.
;;;   sbcl --noinform --non-interactive --load run_logistics.lisp 2>/dev/null > logistics-4.3.1.txt
(require :asdf)
(asdf:initialize-source-registry
 '(:source-registry (:tree "/home/user/lisp/") (:tree "/home/user/shop-planner/shop3/") :inherit-configuration))
(handler-bind ((warning #'muffle-warning)) (asdf:load-system :shop3))
(in-package :shop-user)
(setf shop:*define-silently* t *print-pretty* nil)
(defparameter *dir* "/home/user/shop-planner/shop3/shop3/examples/logistic/")
(defparameter *sizes* '(15 20 25 30 35 40 45 50 55 60))
(let ((*standard-output* (make-broadcast-stream)))
  (load (concatenate 'string *dir* "logistic.lisp"))
  (dolist (n *sizes*) (load (format nil "~aLog_ran_problems_~a.lisp" *dir* n)))
  (load (merge-pathnames "logistics-cases.lisp" (directory-namestring *load-truename*))))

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

(defun run-case (name)
  (let ((out (make-string-output-stream)) plans (err nil))
    (handler-case (let ((*standard-output* out))
                    (setf plans (find-plans name :which :first :verbose :stats)))
      (error (e) (setf err (substitute #\Space #\Newline (princ-to-string e)))))
    (format t "CASE ~(~a~) first -~%" name)
    (if err (format t "ERROR ~a~%" err)
        (progn (format t "STATS ~a~%" (totals-row (get-output-stream-string out)))
               (format t "PLANS ~a~%" (length plans))
               (dolist (p plans) (format t "PLAN ~a~%" (fmt-plan p)))))))

(dolist (n *sizes*)
  (loop for i from 1 to 10 do (run-case (intern (string-upcase (format nil "log-ran-~a-~a" n i)) :shop-user))))

(dolist (c '(lg_2_1_2 lg_3_1_4 lg_3_2_5 lg_4_2_6 lg_4_2_8 lg_5_2_8 lg_5_3_10 lg_6_3_12 lg_6_3_15 lg_8_3_15))
  (run-case c))
