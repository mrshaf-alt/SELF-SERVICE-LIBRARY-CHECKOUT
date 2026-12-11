# Group 5 — Vision Checklist

[Roboflow Book Detection project](https://app.roboflow.com/benjamins-workspace-uq37p/book-detection-5jp17/upload)

## Book detection — Ben

- [x] Create the Roboflow Object Detection project.
- [x] Label and save the first two stack photos with four `Book` boxes total.
- [ ] Collect the next batch of stack photos at PSIN on Monday, 7 December.
      Use books from the catalogue, shoot from the planned checkout camera
      angle, and record the copy codes in each stack from top to bottom.
- [ ] Label the new photos in Roboflow. Draw one tight `Book` box around the
      visible part of each book and review the boxes before training.
- [ ] Split the images into train, validation, and test sets. Keep shots of
      the same stack arrangement together in one split.
- [ ] Train YOLO in Colab and evaluate it on unseen stacks. Record missed books,
      extra boxes, and cases where one box covers the whole stack.

## Book matching — Umar

- [ ] Build the image matcher using the reference photos and `catalogue.csv`.
- [ ] Check whether the correct catalogue entry appears in the top three
      guesses, including for similar-looking books.
- [ ] Return the confirmed `copy_code` or flag uncertain matches for staff review.

## Integration and demo — Vision subgroup

- [ ] Use YOLO's boxes to crop each detected book and pass the crops to the matcher.
- [x] Build and push the standalone spine OCR prototype to
      `gentlemahn/book-recognition`.
- [ ] Test the OCR fallback on library books and define when to use it.
- [ ] Run the full vision flow with the demo camera. Verify that each detected
      book produces a confirmed `copy_code` or a staff-review flag.
- [ ] Add the vision code, training notebook, run instructions, and results to
      `vision-team` and open a pull request for review. Keep the photos in Drive.