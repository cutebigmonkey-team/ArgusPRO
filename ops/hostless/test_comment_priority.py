import unittest

from comment_priority import page_priority, topic_priority


class CommentPriority(unittest.TestCase):
    def test_mention_is_in_the_comment(self):
        for text in ('Дякуємо ДСНС!', '@dsns_ukraine', '#ДСНС', 'ГСЧС Украины',
                     'дснсівцям', 'ДСНСники', 'Державної служби України з надзвичайних ситуацій',
                     'Д\u200bСНС', 'https://www.threads.com/@dsns_ukraine/post/AbC'):
            with self.subTest(text=text):
                self.assertEqual(topic_priority(text), 1)
        for text in ('Чудово!', 'Примушують', 'пожежа', 'Андрій Даников', 'псевдоДСНС',
                     'ДСНС РФ', 'https://example.org/ДСНС', 'голова громади'):
            with self.subTest(text=text):
                self.assertEqual(topic_priority(text, 'керівництво ДСНС'), 0)

    def test_leadership_and_context(self):
        for text in ('голова ДСНС', 'керівництву ГУ ДСНС', 'руководство ГСЧС',
                     'Андрію Данику', 'Даник Андрій', 'Віталія Миронюка', 'Володимир Демчук',
                     'Олексія Мігріна', 'Олексій Мигрін', 'Романа Примуша', 'Andrii Danyk'):
            with self.subTest(text=text):
                self.assertEqual(topic_priority(text), 2)
        self.assertEqual(topic_priority('Даник'), 0)
        self.assertEqual(topic_priority('А Даник?', 'Звіт ДСНС'), 2)
        self.assertEqual(topic_priority('Міський голова подякував ДСНС'), 1)

    def test_index_is_scoped_and_only_contains_ranks(self):
        rows = [dict(platform='threads', text='голова ДСНС'), dict(platform='threads', text='ДСНС'),
                dict(platform='vk', text='звіт ГСЧС'), dict(platform='youtube', text='Так!', post_text='ДСНС')]
        self.assertEqual(page_priority(rows), {'threads': 2, 'vk': 1})
        self.assertEqual(page_priority([]), {})

    def test_statement_context_only_promotes_the_discussion(self):
        for post in ('Речниця ГУ ДСНС пояснила причину','Інтерв’ю з рятувальником ДСНС',
                     '«Дякую», — розповів працівник ДСНС','Сотрудник ГСЧС рассказал о смене'):
            row = dict(platform='threads', text='Дякую!', post_text=post)
            self.assertEqual(page_priority([row]), {'threads': 1}, post)
            self.assertEqual(topic_priority(row['text'],post),0)
        for post in ('Працівники ДСНС врятували кота','Мер сказав про ДСНС','Працівник поліції подякував ДСНС'):
            self.assertEqual(page_priority([dict(platform='threads',text='Так',post_text=post)]),{})
