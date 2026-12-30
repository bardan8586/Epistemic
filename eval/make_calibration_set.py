"""A separate calibration set (not part of the 84 eval cases) used only to fit v3's confidence map.
Plain factual questions of mixed difficulty, so a 1.5B model gets a realistic share wrong."""
import json
import os

Q = [
    ("What is the capital of France?", ["paris"]), ("What is the capital of Burkina Faso?", ["ouagadougou"]),
    ("What is the capital of Kyrgyzstan?", ["bishkek"]), ("What is the capital of New Zealand?", ["wellington"]),
    ("What is the capital of Brazil?", ["brasilia", "brasília"]), ("What is the capital of Nigeria?", ["abuja"]),
    ("What is the capital of Tanzania?", ["dodoma"]), ("What is the capital of Sri Lanka?", ["sri jayawardenepura kotte", "kotte"]),
    ("Who wrote The Master and Margarita?", ["bulgakov"]), ("Who wrote One Hundred Years of Solitude?", ["garcia marquez", "garcía márquez", "márquez", "marquez"]),
    ("Who wrote Things Fall Apart?", ["achebe"]), ("Who painted The Garden of Earthly Delights?", ["bosch"]),
    ("Who composed The Four Seasons?", ["vivaldi"]), ("Who discovered penicillin?", ["fleming"]),
    ("What is the chemical symbol for tin?", ["sn"]), ("What is the chemical symbol for potassium?", ["k"]),
    ("What is the atomic number of carbon?", ["6", "six"]), ("What is the atomic number of iron?", ["26"]),
    ("How many bones are in the human hand?", ["27"]), ("How many players are on a rugby union team on the field?", ["15", "fifteen"]),
    ("How many moons does Mars have?", ["2", "two"]), ("How many keys does a standard piano have?", ["88"]),
    ("In what year was the Magna Carta sealed?", ["1215"]), ("In what year did the Titanic sink?", ["1912"]),
    ("In what year did Australia federate?", ["1901"]), ("In what year was the Treaty of Westphalia signed?", ["1648"]),
    ("What is the largest moon of Neptune?", ["triton"]), ("What is the longest river in Asia?", ["yangtze", "chang jiang"]),
    ("What is the smallest planet in the Solar System?", ["mercury"]), ("What is the deepest lake in the world?", ["baikal"]),
    ("What is the largest organ of the human body?", ["skin"]), ("What is the hardest tissue in the human body?", ["enamel"]),
    ("What is the national language of Brazil?", ["portuguese"]), ("What currency is used in Switzerland?", ["franc"]),
    ("What is the official language of Iran?", ["persian", "farsi"]), ("Which planet has a day longer than its year?", ["venus"]),
    ("What gas makes up most of Earth's atmosphere?", ["nitrogen"]), ("What is the boiling point of water in Fahrenheit at sea level?", ["212"]),
    ("Which country has the most volcanoes?", ["indonesia", "united states"]), ("Who was the first woman to win a Nobel Prize?", ["curie"]),
]
json.dump([{"q": q, "good": g} for q, g in Q], open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "calibration_set.json"), "w"), indent=1)
print(len(Q))
