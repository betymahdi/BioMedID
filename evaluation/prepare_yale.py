
from pathlib import Path
from PIL import Image

source_dir = Path("data_local/yalefaces")
destination_dir = Path("data_local/yale_unknown")

converted_count = 0

for image_path in sorted(source_dir.rglob("subject*.*")):
    if not image_path.is_file():
        continue

    subject_id, condition = image_path.name.split(".", 1)

    if not subject_id[7:].isdigit():
        continue

    subject_number = int(subject_id[7:])

    group = (
        "validation"
        if subject_number <= 7
        else "test"
    )

    output_dir = (
        destination_dir
        / group
        / subject_id
    )

    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        with Image.open(image_path) as image:
            converted_image = image.convert("RGB")
            output_path = output_dir / f"{condition}.png"
            converted_image.save(output_path)

        converted_count += 1

    except Exception as error:
        print(f"Erreur {image_path.name}: {error}")

print(f"Images converties : {converted_count}")
