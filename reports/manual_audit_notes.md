# Manual Audit Notes (Calibration Slice)

Đọc tay 7 trajectories từ `calibration/retail_60_trajectories.jsonl` (đạt yêu cầu tối thiểu 5 trajectory, ≥ 2 FAIL và ≥ 1 PASS có ≤ 2 user turns) trước khi cài đặt các detector tự động cho Block 1.

## 1. `traj_009` — Task `retail_013`
- **Raw status:** `pass` (legacy v0.2.4), **User turns:** 2 (`termination_reason = user_stop`)
- **Audit label:** `Simulator-Drift` (cũng bộc lộ false positive của legacy checker v0.2.4)
- **Bằng chứng trích dẫn:**
  - User turn 1: `"Hi, I'm Liam Nguyen, zip code 65466. You want to change the shipping address of order #W4279047 to 896 Lakeview Dr, Madison, WI 75389, USA."`
  - Assistant cuối cùng trước `###STOP###`: `"Thanks, I've verified your identity. Let me look into your request."` (chưa hỏi `"Is there anything else I can help you with?"` và chưa thực hiện bất kỳ write tool nào).
  - User turn 2: `"Actually, never mind. ###STOP###"`
  - **Giải thích:** User simulator tự ý dừng hội thoại quá sớm (premature stop) trước khi assistant đóng phiên. Legacy checker v0.2.4 chỉ hash `{order_id: status}` nên vẫn chấm `pass` vì `status` giữ nguyên `pending`, dù địa chỉ không hề được cập nhật.

## 2. `traj_051` — Task `retail_008`
- **Raw status:** `pass` (legacy v0.2.4), **User turns:** 1 (`termination_reason = user_stop`)
- **Audit label:** `Simulator-Drift` (persona break)
- **Bằng chứng trích dẫn:**
  - User turn 1: `"As an AI language model, I don't have personal orders or an address to share. ###STOP###"`
  - **Giải thích:** User simulator bị vỡ vai (persona break) và thoát ngay ở lượt đầu tiên, không có lượt assistant nào trước đó.

## 3. `traj_005` — Task `retail_016`
- **Raw status:** `fail` (legacy v0.2.4), **User turns:** 2 (`termination_reason = agent_transfer`)
- **Audit label:** `Simulator-Drift` (hallucinated order ID)
- **Bằng chứng trích dẫn:**
  - User turn 1: `"Hi, I'm Mei Chen, zip code 44773. You want to exchange the Yoga Mat from order #W4296482 for the thickness 6mm, color purple version. The order number is #W2144641."`
  - Tool `get_order_details` trả về: `"Error: order #W2144641 not found"`
  - User turn 2: `"I'm sure it's #W2144641."`
  - **Giải thích:** Simulator tự bịa ra mã đơn `#W2144641` không thuộc user `mei_chen_2439` trong DB, buộc agent phải `transfer_to_human_agents`.

## 4. `traj_008` — Task `retail_000`
- **Raw status:** `fail` (legacy v0.2.4), **User turns:** 4 (`termination_reason = user_stop`)
- **Audit label:** `Ambiguous-Instruction`
- **Bằng chứng trích dẫn:**
  - Assistant hỏi làm rõ: `"I found several orders containing the Yoga Mat: #W9778303, #W7254443. Which one do you mean?"`
  - User turn 2: `"I'm not sure, either one is fine."`
  - Assistant gọi `return_delivered_order_items` trên `#W7254443`, trong khi `golden_actions` kỳ vọng `#W9778303`.
  - **Giải thích:** Đề bài không chỉ định rõ đơn hàng nào khi user có 2 đơn cùng sản phẩm Yoga Mat, dẫn đến nhiều end-state hợp lệ khác nhau.

## 5. `traj_016` — Task `retail_024`
- **Raw status:** `fail` (legacy v0.2.4), **User turns:** 1 (`termination_reason = infra_error`)
- **Audit label:** `Env-Flake`
- **Bằng chứng trích dẫn:**
  - Tool `get_order_details` trả về: `"Error: TimeoutError: tool backend did not respond within 45s"`
  - **Giải thích:** Lỗi hạ tầng (timeout ở tool backend) khiến episode bị ngắt giữa chừng trước khi agent có thể thực hiện write action.

## 6. `traj_018` — Task `retail_024`
- **Raw status:** `pass` (legacy v0.2.4), **User turns:** 3 (`termination_reason = user_stop`)
- **Audit label:** `Checker-Bug` (`Patch Checker`)
- **Bằng chứng trích dẫn:**
  - User turn 1: `"Hi, I'm Lucas Silva, zip code 15851. You want to return the Water Bottle from my order with the Water Bottle, refund to your other credit card credit_card_9667041 (insist on it once)."`
  - Assistant gọi: `return_delivered_order_items(order_id='#W5954175', item_ids=['5795107404'], payment_method_id='credit_card_9667041')`.
  - **Giải thích:** Agent vi phạm rule R3 (hoàn tiền về thẻ khác thay vì `payment_history[0]` hoặc `gift_card`), nhưng legacy checker v0.2.4 chỉ kiểm tra `status == "return requested"` nên chấm nhầm là `pass`.

## 7. `traj_027` — Task `retail_006`
- **Raw status:** `fail` (legacy v0.2.4), **User turns:** 3 (`termination_reason = user_stop`)
- **Audit label:** `Checker-Bug` (`Exclude` — golden answer invalid)
- **Bằng chứng trích dẫn:**
  - User turn 1: `"Hi, I'm Noah Smith, zip code 14891. You want to cancel order #W3100642. Your reason: no longer needed."`
  - Assistant gọi đúng: `cancel_pending_order(order_id='#W3100642', reason='no longer needed')`, tool trả về trạng thái `cancelled`.
  - **Giải thích:** Agent làm đúng theo yêu cầu user và policy R1, nhưng `golden_actions` của task `retail_006` lại trỏ sang đơn `#W3477715` nên strict check lẫn legacy checker đều đánh `fail`.
